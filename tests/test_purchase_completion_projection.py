import unittest
from progress_completion import completed_procurement_ids, projected_progress, projected_status
from work_order_operations import update_order_operation_state, WorkOrderOperationError
from admin_mode import AdminMode
import test_progress_completion as fixture

class PurchaseCompletionTests(unittest.TestCase):
    def setUp(self):
        fixture.CompletionProjectionTests.setUp(self)

    def complete(self):
        update_order_operation_state(self.c,31,'完了','2026-12-14',sync_procurement=True)

    def test_purchase_completion_is_visible_without_receipt(self):
        self.complete()
        before=self.c.total_changes
        self.assertEqual(completed_procurement_ids(self.c),{3})
        self.assertEqual(projected_status('部品購入','発注済',True),'完了')
        self.assertEqual(projected_progress(25,True),100)
        self.assertEqual(self.c.execute('SELECT status FROM procurements WHERE id=3').fetchone()[0],'発注済')
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM mes_work_order_quantity_records').fetchone()[0],0)
        self.assertEqual(self.c.total_changes,before)

    def test_partial_work_does_not_complete(self):
        self.c.execute('INSERT INTO mes_work_order_quantity_records VALUES(31,5,5,0,NULL)')
        self.assertNotIn(3,completed_procurement_ids(self.c))
        self.assertEqual(projected_status('部品購入','発注済',False),'発注済')
        self.assertEqual(projected_progress(25,False),25)

    def test_admin_reopen_reverts_projection(self):
        self.complete()
        with self.assertRaises(WorkOrderOperationError):
            update_order_operation_state(self.c,31,'着手中',sync_procurement=True)
        mode=AdminMode(); mode.set_enabled(True,confirmed=True)
        update_order_operation_state(self.c,31,'着手中',sync_procurement=True,mode=mode)
        self.assertNotIn(3,completed_procurement_ids(self.c))

    def test_split_or_partial_instruction_does_not_complete(self):
        self.complete()
        self.c.execute('UPDATE mes_work_orders SET planned_quantity=4 WHERE id=3')
        self.assertNotIn(3,completed_procurement_ids(self.c))
        self.c.execute('UPDATE mes_work_orders SET planned_quantity=10 WHERE id=3')
        self.c.execute("INSERT INTO mes_work_order_sources VALUES(5,'individual',30,0)")
        self.assertNotIn(3,completed_procurement_ids(self.c))

    def test_receipt_and_stock_labels_are_preserved(self):
        for status in ('納入済','入庫済','出庫済'):
            self.assertEqual(projected_status('部品購入',status,True),status)
