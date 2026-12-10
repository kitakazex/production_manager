import unittest
import test_assembly_working_schedule as fixtures
from assembly_schedule import preview_bulk_assembly_schedule, apply_bulk_assembly_schedule, AssemblyExpansionError

class BulkScheduleTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.AssemblyWorkingScheduleTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.c = fixture.c
        self.c.executescript("""
        INSERT INTO production_orders(id,production_no,series,assembly_process,due_date) VALUES(3,'B','M','ID-001','2027-01-15'),(4,'B','M','ID-002','2027-01-15'),(5,'C','UNKNOWN','X','2027-01-15');
        INSERT INTO assembly_plan_master_links VALUES(3,1),(4,2);
        """)
    def test_preview_and_exception(self):
        before=list(self.c.iterdump())
        a,b,c=preview_bulk_assembly_schedule(self.c)
        self.assertEqual([a['number'],b['number'],c['number']],['A','B','C'])
        self.assertEqual(a['final_due'],'2027-01-10')
        self.assertEqual(b['final_due'],'2027-01-15')
        self.assertTrue(c['error'])
        self.assertEqual(before,list(self.c.iterdump()))
    def test_selected_only_and_customer_due(self):
        a,b,c=preview_bulk_assembly_schedule(self.c)
        self.assertEqual(apply_bulk_assembly_schedule(self.c,[b]),2)
        self.assertIsNone(self.c.execute('SELECT assembly_finish_date FROM production_orders WHERE id=1').fetchone()[0])
        self.assertEqual(self.c.execute('SELECT due_date FROM production_orders WHERE id=4').fetchone()[0],'2027-01-15')
        self.assertEqual(self.c.execute('SELECT assembly_finish_date FROM production_orders WHERE id=4').fetchone()[0],b['plan'][-1]['due'])
    def test_stale_selection_rolls_back_all(self):
        a,b,c=preview_bulk_assembly_schedule(self.c)
        with self.c:
            self.c.execute("UPDATE production_orders SET due_date='2027-01-20' WHERE production_no='B'")
        before=list(self.c.iterdump())
        with self.assertRaises(AssemblyExpansionError): apply_bulk_assembly_schedule(self.c,[a,b])
        self.assertEqual(before,list(self.c.iterdump()))
    def test_existing_finish_priority_and_missing_settings(self):
        with self.c:
            self.c.execute("UPDATE production_orders SET assembly_finish_date='2027-01-12' WHERE id=2")
        self.assertEqual(preview_bulk_assembly_schedule(self.c,['A'])[0]['final_due'],'2027-01-12')
        with self.c:
            self.c.execute('UPDATE assembly_process_masters SET collection_gap_days=NULL WHERE id=1')
        self.assertTrue(preview_bulk_assembly_schedule(self.c,['A'])[0]['error'])
    def test_unchanged_plan_no_update(self):
        a=preview_bulk_assembly_schedule(self.c,['A'])[0]
        apply_bulk_assembly_schedule(self.c,[a])
        a=preview_bulk_assembly_schedule(self.c,['A'])[0]
        self.assertEqual(apply_bulk_assembly_schedule(self.c,[a]),0)
