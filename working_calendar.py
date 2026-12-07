"""Read-only working-day arithmetic. No schedule or calendar writes."""
from dataclasses import dataclass
from datetime import date, timedelta
from types import MappingProxyType


class CalendarCalculationError(ValueError):
    pass


def _day(value):
    if type(value) is not date:
        raise CalendarCalculationError('日付はdate型で指定してください。')
    return value


def _integer(value):
    if type(value) is not int:
        raise CalendarCalculationError('日数は整数で指定してください。')
    return value


def _step(day, direction):
    try:
        return day + timedelta(days=direction)
    except OverflowError as exc:
        raise CalendarCalculationError('計算日付が有効範囲を超えました。') from exc


@dataclass(frozen=True)
class WorkingCalendar:
    """Immutable snapshot; load again for a fresh preview after edits."""
    working_weekdays: frozenset
    holidays: frozenset
    overrides: object

    def __post_init__(self):
        object.__setattr__(self, 'working_weekdays', frozenset(self.working_weekdays))
        object.__setattr__(self, 'holidays', frozenset(self.holidays))
        object.__setattr__(self, 'overrides', MappingProxyType(dict(self.overrides)))
        if not self.working_weekdays or not self.working_weekdays <= set(range(7)):
            raise CalendarCalculationError('標準稼働曜日が不正です。')

    @classmethod
    def load(cls, conn):
        # One SQLite statement gives a consistent read snapshot without committing
        # or starting a transaction owned by the caller.
        rows = conn.execute('''SELECT 'weekday', weekday, working FROM working_calendar_weekdays
            UNION ALL SELECT 'holiday', day, 0 FROM working_calendar_holidays
            UNION ALL SELECT 'override', day, working FROM working_calendar_overrides''').fetchall()
        weekdays, holidays, overrides = {}, set(), {}
        try:
            for kind, key, value in rows:
                if kind == 'weekday':
                    weekdays[key] = value
                else:
                    day = date.fromisoformat(key)
                    if day.isoformat() != key:
                        raise ValueError('noncanonical date')
                    if kind == 'holiday':
                        holidays.add(day)
                    else:
                        overrides[day] = bool(value)
        except (ValueError, TypeError) as exc:
            raise CalendarCalculationError('カレンダーの日付が不正です。') from exc
        if set(weekdays) != set(range(7)):
            raise CalendarCalculationError('標準稼働曜日の登録が不足しています。')
        return cls(frozenset(k for k,v in weekdays.items() if v), holidays, overrides)

    def is_working_day(self, day):
        _day(day)
        if day in self.overrides:
            return self.overrides[day]
        return day not in self.holidays and day.weekday() in self.working_weekdays

    def previous_working_day(self, day, *, inclusive=False):
        return self._seek(day, -1, inclusive)

    def next_working_day(self, day, *, inclusive=False):
        return self._seek(day, 1, inclusive)

    def _seek(self, day, direction, inclusive):
        _day(day)
        if not inclusive:
            day = _step(day, direction)
        while not self.is_working_day(day):
            day = _step(day, direction)
        return day

    def add_working_days(self, day, days):
        """Signed offset, excluding the starting day; zero preserves it."""
        _day(day)
        _integer(days)
        if abs(days) > (date.max - date.min).days:
            raise CalendarCalculationError('計算日数が有効範囲を超えました。')
        direction = 1 if days >= 0 else -1
        for _ in range(abs(days)):
            day = self._seek(day, direction, False)
        return day

    def count_working_days(self, start, end):
        """Count both endpoints; reversed intervals are invalid."""
        _day(start); _day(end)
        if end < start:
            raise CalendarCalculationError('終了日は開始日以降を指定してください。')
        return sum(self.is_working_day(date.fromordinal(n))
                   for n in range(start.toordinal(), end.toordinal()+1))

    def backward_schedule(self, due, duration):
        """Return (start, finish); nonworking due rolls back, never forward.

        The caller retains the original requested due independently.
        """
        _day(due); _integer(duration)
        if duration < 1:
            raise CalendarCalculationError('工程所要日数は1日以上を指定してください。')
        finish = self.previous_working_day(due, inclusive=True)
        return self.add_working_days(finish, -(duration-1)), finish
