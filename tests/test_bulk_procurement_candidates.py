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


class CandidatePartFilterTest(unittest.TestCase):
    def test_selectable_compatible_serials_only(self):
        from bulk_procurement_candidates import candidate_part_numbers, selectable_requirement
        def make(pid,serial,part,qty=1,drawing='D',material='S',status='計画',progress=0):
            return (pid,pid,serial,'M','ID-001',part,'part',qty,drawing,material,None,status,None,1,progress)
        rows=[
            make(1,'A','COMMON'), make(2,'B','COMMON'), make(3,'C','COMMON',progress=1),
            make(4,'A','SAME'),make(5,'A','SAME'),
            make(6,'A','BLOCK'),make(7,'B','BLOCK'),
            make(8,'A','MISMATCH'),make(9,'B','MISMATCH',drawing='E'),
            make(10,'A','CLOSED'),make(11,'B','CLOSED',status='完了'),
            make(12,'A','HOLD'),make(13,'B','HOLD',status='保留'),
            make(14,'A','ZERO'),make(15,'B','ZERO',qty=0),
            make(16,'A','MIX'),make(17,'B','MIX'),make(18,'C','MIX',material='X'),
            make(19,'A','ONLY')]
        blocked={7:'個別製作指示発行済み'}
        self.assertEqual(candidate_part_numbers(rows,blocked),['COMMON','MIX'])
        self.assertEqual(candidate_part_numbers(rows,blocked,' common '),['COMMON'])
        self.assertEqual(candidate_part_numbers(rows,blocked,'COMMON',candidates_only=False),['COMMON'])
        self.assertEqual(candidate_part_numbers(rows,blocked,candidates_only=False),sorted({r[5] for r in rows}))
        self.assertEqual(candidate_part_numbers(rows,{**blocked,2:'まとめ手配登録済み'},'COMMON'),[])
        self.assertFalse(selectable_requirement(rows[2],blocked))
        self.assertFalse(selectable_requirement(rows[14],blocked))

    def test_real_blocked_state_and_released_candidate(self):
        from test_db_fixture import make_test_db
        from bulk_procurement_candidates import candidate_part_numbers, unavailable_requirements
        from procurement_requirements import search_requirements
        from bulk_procurement_orders import ensure_bulk_orders
        with make_test_db() as c:
            # Existing TEST-PART demand is serial 2001. Add a second serial.
            c.execute("INSERT INTO production_orders(id,series,production_no,assembly_process,created_at,updated_at) VALUES(10,'TEST-MODEL','2002','ID-001','t','t')")
            c.execute("INSERT INTO parts(id,production_order_id,part_no,quantity,drawing_no,material,created_at,updated_at) SELECT 10,10,part_no,quantity,drawing_no,material,'t','t' FROM parts WHERE id=1")
            c.execute("INSERT INTO procurements(part_id,process_order,status,created_at,updated_at) VALUES(10,10,'未手配','t','t')")
            ensure_bulk_orders(c)
            def candidates():
                return candidate_part_numbers(search_requirements(c),unavailable_requirements(c))
            self.assertIn('TEST-PART',candidates())
            c.execute("UPDATE procurements SET status='発注済' WHERE part_id=10")
            self.assertNotIn('TEST-PART',candidates())
            c.execute("UPDATE procurements SET status='未手配' WHERE part_id=10")
            self.assertIn('TEST-PART',candidates())
            c.execute("INSERT INTO bulk_procurement_orders(id,order_no,part_no,quantity,earliest_start,planned_start,planned_due,duration,minimum_quantity,route_json) VALUES(1,'BULK-TEST','TEST-PART',2,'2026-12-01','2026-12-01','2026-12-02',1,1,'[null,null,[]]')")
            c.execute("INSERT INTO bulk_procurement_demands VALUES(1,10,'2002','ID-001',2,'2026-12-02')")
            self.assertNotIn('TEST-PART',candidates())
            c.execute("DELETE FROM bulk_procurement_demands WHERE bulk_order_id=1")
            self.assertIn('TEST-PART',candidates())
