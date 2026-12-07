import sqlite3
import unittest
from datetime import date
from working_calendar import WorkingCalendar
from bulk_procurement_candidates import ensure_candidate_settings, save_minimum, minimum_quantity, evaluate


def row(pid, prod, qty, due, progressed=0):
    return (pid,pid,prod,'model','assembly','COMMON-001','part',qty,'','',due,'計画',None,1,progressed)


class BulkCandidatesTest(unittest.TestCase):
    def setUp(self):
        self.cal=WorkingCalendar(frozenset(range(5)),frozenset(),{})
        self.rows=[row(1,'A',10,'2026-12-07'),row(2,'B',20,'2026-12-18')]
        self.start=date(2026,12,1)

    def test_candidate(self):
        q,d,a,s,state=evaluate(self.rows,30,self.start,4,self.cal)
        self.assertEqual((q,d,a,s),(30,date(2026,12,4),4,self.start))
        self.assertTrue(state.startswith('まとめ手配候補'))

    def test_insufficient_days_and_quantity(self):
        self.assertIn('日数不足',evaluate(self.rows,30,self.start,5,self.cal)[-1])
        self.assertIn('最小個数未満',evaluate(self.rows,31,self.start,4,self.cal)[-1])

    def test_missing_or_progressed(self):
        self.assertIn('判定保留',evaluate(self.rows,30,self.start,None,self.cal)[-1])
        self.assertIn('判定保留',evaluate([self.rows[0],row(2,'B',20,None)],30,self.start,4,self.cal)[-1])
        self.assertIn('要確認',evaluate([self.rows[0],row(2,'B',20,'2026-12-18',1)],30,self.start,4,self.cal)[-1])

    def test_settings(self):
        with sqlite3.connect(':memory:') as c:
            ensure_candidate_settings(c)
            self.assertIsNone(minimum_quantity(c,'COMMON-001'))
            save_minimum(c,'COMMON-001',30); save_minimum(c,'COMMON-001',40)
            self.assertEqual(minimum_quantity(c,'COMMON-001'),40)
            self.assertIsNone(minimum_quantity(c,'OTHER'))
            with self.assertRaises(ValueError): save_minimum(c,'COMMON-001',0)
