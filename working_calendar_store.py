"""Standard company calendar; independent of existing schedule records."""
import calendar
import csv
import io
from datetime import date, timedelta


def ensure_calendar_tables(conn):
    with conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS working_calendar_weekdays (
            weekday INTEGER PRIMARY KEY CHECK(weekday BETWEEN 0 AND 6),
            working INTEGER NOT NULL CHECK(working IN (0,1)))''')
        conn.executemany('INSERT OR IGNORE INTO working_calendar_weekdays VALUES (?,?)',
                         [(i, int(i < 5)) for i in range(7)])
        conn.execute('''CREATE TABLE IF NOT EXISTS working_calendar_holidays (
            day TEXT PRIMARY KEY, name TEXT NOT NULL)''')
        conn.execute('''CREATE TABLE IF NOT EXISTS working_calendar_overrides (
            day TEXT PRIMARY KEY, working INTEGER NOT NULL CHECK(working IN (0,1)),
            note TEXT NOT NULL DEFAULT '')''')


def weekdays(conn):
    return dict(conn.execute('SELECT weekday, working FROM working_calendar_weekdays'))


def save_weekdays(conn, values):
    if len(values) != 7 or not any(values):
        raise ValueError('標準稼働曜日を1日以上選択してください。')
    with conn:
        conn.executemany('UPDATE working_calendar_weekdays SET working=? WHERE weekday=?',
                         [(int(bool(v)), i) for i,v in enumerate(values)])


def set_period(conn, start, end, working, note=''):
    if end < start or (end-start).days > 3660:
        raise ValueError('期間は開始日から終了日まで（最大3661日）を指定してください。')
    days = [(start+timedelta(days=i)).isoformat() for i in range((end-start).days+1)]
    with conn:
        if working is None:
            conn.executemany('DELETE FROM working_calendar_overrides WHERE day=?', [(d,) for d in days])
        else:
            conn.executemany('''INSERT INTO working_calendar_overrides VALUES (?,?,?)
                ON CONFLICT(day) DO UPDATE SET working=excluded.working,note=excluded.note''',
                [(d,int(bool(working)),note.strip()) for d in days])


def parse_holiday_csv(raw):
    for encoding in ('utf-8-sig','cp932'):
        try:
            content = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError('CSVの文字コードを認識できません。')
    rows = list(csv.reader(io.StringIO(content)))
    if not rows or len(rows[0]) != 2 or '月日' not in rows[0][0] or '名称' not in rows[0][1]:
        raise ValueError('内閣府の祝日CSVを指定してください。')
    result = {}
    for i,row in enumerate(rows[1:],2):
        if not row or not any(row):
            continue
        try:
            if len(row)!=2 or not row[1].strip(): raise ValueError()
            y,m,d = map(int,row[0].strip().replace('-','/').split('/'))
            key = date(y,m,d).isoformat()
            if key in result and result[key]!=row[1].strip(): raise ValueError()
            result[key]=row[1].strip()
        except ValueError as exc:
            raise ValueError(f'CSV {i}行目の日付または名称が不正です。') from exc
    if not result: raise ValueError('祝日データがありません。')
    return result


def import_holidays(conn, rows):
    with conn:
        conn.executemany('''INSERT INTO working_calendar_holidays VALUES (?,?)
            ON CONFLICT(day) DO UPDATE SET name=excluded.name''', rows.items())


def month_days(conn, year, month):
    start=date(year,month,1)
    end=date(year,month,calendar.monthrange(year,month)[1])
    args=(start.isoformat(),end.isoformat())
    holidays=dict(conn.execute('SELECT day,name FROM working_calendar_holidays WHERE day BETWEEN ? AND ?',args))
    overrides={r[0]:(r[1],r[2]) for r in conn.execute('SELECT day,working,note FROM working_calendar_overrides WHERE day BETWEEN ? AND ?',args)}
    standard=weekdays(conn)
    result={}
    for i in range(1,end.day+1):
        d=date(year,month,i); key=d.isoformat(); holiday=holidays.get(key,'')
        if key in overrides:
            work,note=overrides[key]; source='個別設定'
        elif holiday:
            work,note,source=0,holiday,'祝日'
        else:
            work,note,source=standard[d.weekday()],'','標準曜日'
        result[d]=(bool(work),source,note,holiday)
    return result
