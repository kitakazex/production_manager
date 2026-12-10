import unittest
import test_procurement_working_schedule as fixture_module
from procurement_schedule import preview_production_procurement, apply_production_procurement, ProcurementScheduleError

class AllProductionScheduleTests(unittest.TestCase):
    def setUp(self):
        fixture = fixture_module.ProcurementWorkingScheduleTests('test_readonly_and_strict_prior')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.c = fixture.c
        self.c.executescript('''INSERT INTO production_orders VALUES(2,'B','assembly','2026-12-14');
        INSERT INTO parts VALUES(3,2,'P','second production');
        INSERT INTO procurements(id,part_id,process_order,procurement_type,processing_details,vendor,status) VALUES(3,3,10,'加工','first','','未手配'),(4,3,20,'加工','last','','未手配');''')
    def test_all_readonly_and_distinct_dates(self):
        before = list(self.c.iterdump())
        rows = preview_production_procurement(self.c)
        self.assertEqual([(r['production_no'],r['part_id'],r['status']) for r in rows], [('A',1,'計算成功'),('A',2,'計算不可'),('B',3,'計算成功')])
        self.assertEqual([r['plan'][-1][7] for r in rows if r['plan']], ['2026-12-04','2026-12-11'])
        self.assertEqual(before,list(self.c.iterdump()))
    def test_selective_apply(self):
        rows = preview_production_procurement(self.c)
        self.assertEqual(apply_production_procurement(self.c,[rows[2]]),(1,2))
        self.assertIsNone(self.c.execute('SELECT due_date FROM procurements WHERE id=1').fetchone()[0])
    def test_cross_production_rollback(self):
        rows = preview_production_procurement(self.c)
        self.c.execute("UPDATE production_orders SET parts_completion_date='2026-12-15' WHERE id=2"); self.c.commit()
        before = list(self.c.iterdump())
        with self.assertRaises(ProcurementScheduleError): apply_production_procurement(self.c,[rows[0],rows[2]])
        self.assertEqual(before,list(self.c.iterdump()))
    def test_existing_scope(self):
        self.assertEqual([r['part_id'] for r in preview_production_procurement(self.c,'B','assembly')],[3])
        self.assertEqual(preview_production_procurement(self.c,'B','other'),[])

    def test_unchanged_success_is_explicit_and_noop(self):
        rows = preview_production_procurement(self.c)
        apply_production_procurement(self.c, [r for r in rows if r['status'] == '計算成功'])
        before = list(self.c.iterdump())
        rows = preview_production_procurement(self.c)
        chosen = [r for r in rows if r['status'] == '計算成功']
        self.assertEqual(len(chosen), 2)
        self.assertTrue(all('変更なし' in r['reason'] for r in chosen))
        self.assertEqual(apply_production_procurement(self.c, chosen), (0,0))
        self.assertEqual(before, list(self.c.iterdump()))

    def test_mixed_changed_and_unchanged(self):
        rows = preview_production_procurement(self.c)
        apply_production_procurement(self.c, [rows[0]])
        rows = preview_production_procurement(self.c)
        self.assertIn('変更なし', rows[0]['reason'])
        self.assertEqual(rows[2]['reason'], '')
        self.assertEqual(apply_production_procurement(self.c, [rows[0], rows[2]]), (1,2))
