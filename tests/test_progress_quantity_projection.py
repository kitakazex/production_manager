import unittest
import test_progress_completion as fixture
from progress_quantity_projection import procurement_quantities, quantity_labels

class QuantityProjectionTests(unittest.TestCase):
    def setUp(self):
        fixture.CompletionProjectionTests.setUp(self)
    def test_zero_is_recorded_zero_not_unlinked(self):
        self.assertEqual(quantity_labels(self.c,1)['加工実績'],'0 個')
        self.assertEqual(quantity_labels(self.c,999)['加工実績'],'未連携')
    def test_cumulative_and_deleted_records_and_handoff(self):
        self.c.executescript('''INSERT INTO mes_work_order_quantity_records VALUES(11,4,3,1,NULL),(11,3,2,1,NULL),(11,2,2,0,'deleted');
        INSERT INTO mes_work_order_handoffs VALUES(11,21,3,NULL),(11,21,1,'deleted');''')
        before=self.c.total_changes
        f=procurement_quantities(self.c,1)
        self.assertEqual((f.instructed,f.processed,f.good,f.defective,f.handed_out),(10,7,5,2,3))
        self.assertEqual(procurement_quantities(self.c,2).handed_in,3)
        self.assertEqual(self.c.total_changes,before)
    def test_correction_and_independence(self):
        self.c.execute('INSERT INTO mes_work_order_quantity_records VALUES(11,4,3,1,NULL)')
        self.assertEqual(procurement_quantities(self.c,1).good,3)
        self.c.execute('UPDATE mes_work_order_quantity_records SET good_qty=2,defective_qty=2 WHERE operation_id=11')
        self.assertEqual(procurement_quantities(self.c,1).good,2)
        self.assertEqual(procurement_quantities(self.c,2).good,0)
        self.c.execute("UPDATE mes_work_order_quantity_records SET deleted_at='deleted' WHERE operation_id=11")
        self.assertEqual(procurement_quantities(self.c,1).processed,0)
    def test_additional_independent(self):
        self.c.execute('INSERT INTO mes_work_order_quantity_records VALUES(41,3,2,1,NULL)')
        self.assertEqual(procurement_quantities(self.c,4).instructed,3)
        self.assertEqual(procurement_quantities(self.c,4).good,2)
        self.assertEqual(procurement_quantities(self.c,1).good,0)
    def test_partial_and_split_are_not_zero(self):
        self.c.execute('UPDATE mes_work_orders SET planned_quantity=4 WHERE id=1')
        self.assertIsNone(procurement_quantities(self.c,1))
        self.c.execute('UPDATE mes_work_orders SET planned_quantity=10 WHERE id=1')
        self.c.execute("INSERT INTO mes_work_order_sources VALUES(5,'individual',10,0)")
        self.assertIsNone(procurement_quantities(self.c,1))
