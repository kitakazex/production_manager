import unittest
from datetime import date
from working_calendar import WorkingCalendar
from procurement_requirements import summarize_requirement_schedule, operation_working_days, requirement_delivery_deadline


def step(a,b):
    return (10,'加工','検査','社内',a,b)

class RequirementTests(unittest.TestCase):
    def setUp(self):
        self.cal = WorkingCalendar(range(5), {date(2026,12,14)}, {})
    def test_weekend_holiday(self):
        steps=[step('2026-12-10','2026-12-11'),step('2026-12-15','2026-12-16')]
        self.assertEqual(summarize_requirement_schedule(steps,'2026-12-17',self.cal),('2026-12-10',4,'現カレンダー適合'))
        self.assertEqual(sum(operation_working_days(s,self.cal) for s in steps),4)
    def test_early_delivery(self):
        self.assertEqual(summarize_requirement_schedule([step('2026-12-10','2026-12-11')],'2026-12-17',self.cal)[2],'現カレンダー適合')
    def test_late_delivery(self):
        self.assertIn('納品期限超過',summarize_requirement_schedule([step('2026-12-17','2026-12-17')],'2026-12-17',self.cal)[2])
    def test_gap_overlap(self):
        for a in ['2026-12-16','2026-12-11']:
            self.assertIn('工程間隔要確認',summarize_requirement_schedule([step('2026-12-10','2026-12-11'),step(a,'2026-12-16')],'2026-12-17',self.cal)[2])
    def test_override(self):
        cal=WorkingCalendar(range(5),set(),{date(2026,12,12):True})
        self.assertEqual(requirement_delivery_deadline('2026-12-14',cal),date(2026,12,12))
        self.assertEqual(operation_working_days(step('2026-12-11','2026-12-12'),cal),2)
    def test_nonworking_endpoint(self):
        self.assertIn('非稼働日端点要確認',summarize_requirement_schedule([step('2026-12-12','2026-12-15')],'2026-12-17',self.cal)[2])
    def test_missing_invalid(self):
        for a,b in [(None,None),('2026-12-10',None),('bad','2026-12-10'),('2026-12-11','2026-12-10')]:
            self.assertIsNone(summarize_requirement_schedule([step(a,b)],'2026-12-17',self.cal)[1])
            self.assertIsNone(operation_working_days(step(a,b),self.cal))
        self.assertIn('納品期限算出不可',summarize_requirement_schedule([step('2026-12-10','2026-12-11')],None,self.cal)[2])

class StandardLeadTimeTests(unittest.TestCase):
    def test_master_totals_and_ambiguity(self):
        import sqlite3
        from procurement_requirements import load_standard_lead_times
        with sqlite3.connect(':memory:') as conn:
            conn.executescript('''CREATE TABLE route_masters(id INTEGER, part_no TEXT);
                CREATE TABLE route_master_steps(route_master_id INTEGER, lead_time_days INTEGER);
                INSERT INTO route_masters VALUES (1,'A'),(2,'B'),(3,'B'),(4,'C'),(5,'D');
                INSERT INTO route_master_steps VALUES (1,2),(1,4),(1,2),(4,0);''')
            before=conn.total_changes
            self.assertEqual(load_standard_lead_times(conn,['A','B','C','D','E','A']), {
                'A':(8,'単一マスタ'),'B':(None,'マスタ複数'),'C':(None,'標準LT未設定・不正'),
                'D':(None,'マスタ工程なし'),'E':(None,'マスタ未登録')})
            self.assertEqual(conn.total_changes,before)
