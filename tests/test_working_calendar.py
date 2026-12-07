import sqlite3
import unittest
from datetime import date
from working_calendar import WorkingCalendar, CalendarCalculationError
from working_calendar_store import ensure_calendar_tables, import_holidays, set_period, save_weekdays, month_days


def d(s):
    return date.fromisoformat(s)


class CalendarTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        self.addCleanup(self.conn.close)
        ensure_calendar_tables(self.conn)
        import_holidays(self.conn, {'2026-11-23':'祝日','2027-01-01':'元日','2026-12-25':'テスト祝日'})
        set_period(self.conn,d('2026-12-29'),d('2027-01-03'),False)
        set_period(self.conn,d('2026-12-26'),d('2026-12-26'),True)
        self.cal = WorkingCalendar.load(self.conn)

    def test_month_ui_parity(self):
        for y,m in [(2026,11),(2026,12),(2027,1),(2028,2)]:
            for day, info in month_days(self.conn,y,m).items():
                self.assertEqual(self.cal.is_working_day(day),info[0])

    def test_weekend_holiday_override(self):
        for day, expected in [('2026-12-25',False),('2026-12-26',True),('2026-12-27',False),('2026-12-28',True)]:
            self.assertEqual(self.cal.is_working_day(d(day)),expected)
        set_period(self.conn,d('2027-01-01'),d('2027-01-01'),True)
        self.assertFalse(self.cal.is_working_day(d('2027-01-01')))
        self.assertTrue(WorkingCalendar.load(self.conn).is_working_day(d('2027-01-01')))

    def test_neighbors(self):
        self.assertEqual(self.cal.previous_working_day(d('2026-12-28')),d('2026-12-26'))
        self.assertEqual(self.cal.next_working_day(d('2026-12-28')),d('2027-01-04'))
        self.assertEqual(self.cal.next_working_day(d('2026-12-28'),inclusive=True),d('2026-12-28'))

    def test_offsets(self):
        self.assertEqual(self.cal.add_working_days(d('2027-01-04'),-2),d('2026-12-26'))
        self.assertEqual(self.cal.add_working_days(d('2026-12-26'),2),d('2027-01-04'))
        self.assertEqual(self.cal.add_working_days(d('2027-01-02'),0),d('2027-01-02'))

    def test_count_and_leap(self):
        self.assertEqual(self.cal.count_working_days(d('2026-12-25'),d('2027-01-04')),3)
        self.assertEqual(self.cal.count_working_days(d('2028-02-28'),d('2028-03-01')),3)
        self.assertEqual(self.cal.count_working_days(d('2027-01-01'),d('2027-01-01')),0)

    def test_backward(self):
        self.assertEqual(self.cal.backward_schedule(d('2027-01-03'),1),(d('2026-12-28'),)*2)
        self.assertEqual(self.cal.backward_schedule(d('2027-01-04'),3),(d('2026-12-26'),d('2027-01-04')))
        self.assertEqual(self.cal.backward_schedule(d('2026-12-26'),1),(d('2026-12-26'),)*2)

    def test_custom_weekday(self):
        save_weekdays(self.conn,[False,False,False,False,False,True,False])
        cal=WorkingCalendar.load(self.conn)
        self.assertTrue(cal.is_working_day(d('2027-01-09')))
        self.assertFalse(cal.is_working_day(d('2027-01-04')))

    def test_invalid(self):
        for fn,args in [(self.cal.backward_schedule,(date.today(),0)),(self.cal.add_working_days,(date.today(),True)),(self.cal.count_working_days,(date.max,date.min)),(self.cal.previous_working_day,(date.min,)),(self.cal.next_working_day,(date.max,)),(self.cal.is_working_day,('2026-12-01',))]:
            with self.subTest(fn=fn), self.assertRaises(CalendarCalculationError):
                fn(*args)

    def test_read_only(self):
        before=list(self.conn.iterdump()); changes=self.conn.total_changes
        self.conn.execute('BEGIN')
        cal=WorkingCalendar.load(self.conn)
        cal.backward_schedule(d('2027-01-04'),5)
        self.assertTrue(self.conn.in_transaction)
        self.assertEqual(self.conn.total_changes,changes)
        self.assertEqual(list(self.conn.iterdump()),before)
        self.conn.rollback()

    def test_long_shutdown(self):
        set_period(self.conn,d('2027-01-01'),d('2027-03-31'),False)
        self.assertEqual(WorkingCalendar.load(self.conn).next_working_day(d('2026-12-28')),d('2027-04-01'))


if __name__ == '__main__':
    unittest.main()
