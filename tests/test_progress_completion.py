import sqlite3
import unittest
from progress_completion import (completed_manufacturing_ids, projected_progress,
                                 projected_status, stored_status)
from work_order_operations import update_order_operation_state, WorkOrderOperationError
from admin_mode import AdminMode


class CompletionProjectionTests(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(':memory:')
        self.addCleanup(self.c.close)
        self.c.executescript('''
        CREATE TABLE parts(id,quantity);
        CREATE TABLE procurements(id,part_id,route_id,process_order,procurement_type,status,is_additional,additional_quantity,updated_at);
        CREATE TABLE mes_work_orders(id,planned_quantity);
        CREATE TABLE mes_work_order_operations(id,work_order_id,process_order,process_name,owner_kind,owner_name,work_state,completed_on);
        CREATE TABLE mes_work_order_sources(work_order_id,kind,part_id,route_id);
        CREATE TABLE mes_work_order_operation_sources(operation_id,procurement_id,source_process_order);
        CREATE TABLE mes_work_order_quantity_records(operation_id,processed_qty,good_qty,defective_qty,deleted_at);
        CREATE TABLE mes_work_order_handoffs(from_operation_id,to_operation_id,handed_qty,deleted_at);
        INSERT INTO parts VALUES(10,10),(20,10),(30,10);
        INSERT INTO procurements VALUES(1,10,0,10,'社内製作','発注済',0,NULL,'old'),(2,20,0,10,'社外製作','発注済',0,NULL,'old'),(3,30,0,10,'部品購入','発注済',0,NULL,'old'),(4,10,7,10,'社内製作','発注済',1,3,'old');
        INSERT INTO mes_work_orders VALUES(1,10),(2,10),(3,10),(4,3);
        INSERT INTO mes_work_order_operations VALUES(11,1,10,'加工','社内','A','着手中',NULL),(21,2,10,'外注','社外','A','着手中',NULL),(31,3,10,'購入','社外','A','着手中',NULL),(41,4,10,'追加','社内','A','着手中',NULL);
        INSERT INTO mes_work_order_sources VALUES(1,'individual',10,0),(2,'individual',20,0),(3,'individual',30,0),(4,'individual_additional',10,7);
        INSERT INTO mes_work_order_operation_sources VALUES(11,1,10),(21,2,10),(31,3,10),(41,4,10);
        ''')
    def complete(self, oid):
        update_order_operation_state(self.c,oid,'完了','2026-12-14',sync_procurement=True)
    def test_completion_and_shortage_independent(self):
        with self.c:
            self.c.execute('INSERT INTO mes_work_order_quantity_records VALUES(11,10,8,2,NULL)')
        self.complete(11)
        self.assertEqual(completed_manufacturing_ids(self.c),{1})
        self.assertEqual(projected_progress(25,True),100)
        self.assertEqual(projected_status('社内製作','発注済',True),'完了')
        self.assertEqual(self.c.execute('SELECT good_qty FROM mes_work_order_quantity_records').fetchone()[0],8)
    def test_external_completion_not_receipt(self):
        self.complete(21)
        self.assertEqual(completed_manufacturing_ids(self.c),{2})
        self.assertEqual(projected_status('社外製作','発注済',True),'完了')
        self.assertEqual(self.c.execute('SELECT status FROM procurements WHERE id=2').fetchone()[0],'発注済')
        self.assertEqual(projected_status('社外製作','納入済',True),'納入済')
    def test_purchase_not_falsely_received(self):
        self.complete(31)
        self.assertEqual(completed_manufacturing_ids(self.c),set())
        self.assertEqual(projected_status('部品購入','発注済',False),'発注済')
    def test_reopen_projection_and_guard(self):
        self.complete(11)
        with self.assertRaises(WorkOrderOperationError):
            update_order_operation_state(self.c,11,'着手中',sync_procurement=True)
        self.assertEqual(completed_manufacturing_ids(self.c),{1})
        mode=AdminMode(); mode.set_enabled(True,confirmed=True)
        update_order_operation_state(self.c,11,'着手中',sync_procurement=True,mode=mode)
        self.assertEqual(completed_manufacturing_ids(self.c),set())
        self.assertEqual(projected_progress(25,False),25)
    def test_partial_or_split_or_mismatched_not_complete(self):
        self.complete(11)
        with self.c: self.c.execute('UPDATE mes_work_orders SET planned_quantity=4 WHERE id=1')
        self.assertEqual(completed_manufacturing_ids(self.c),set())
        with self.c:
            self.c.execute('UPDATE mes_work_orders SET planned_quantity=10 WHERE id=1')
            self.c.execute("INSERT INTO mes_work_order_sources VALUES(5,'individual',10,0)")
        self.assertEqual(completed_manufacturing_ids(self.c),set())
        with self.c:
            self.c.execute('DELETE FROM mes_work_order_sources WHERE work_order_id=5')
            self.c.execute('UPDATE mes_work_order_sources SET part_id=20 WHERE work_order_id=1')
        self.assertEqual(completed_manufacturing_ids(self.c),set())
    def test_additional_and_no_write(self):
        self.complete(41)
        before=self.c.total_changes
        self.assertEqual(completed_manufacturing_ids(self.c),{4})
        self.assertEqual(before,self.c.total_changes)
    def test_label_roundtrip(self):
        self.assertEqual(stored_status('社内製作','手配済'),'発注済')
        self.assertEqual(projected_status('社内製作','発注済',False),'手配済')
        self.assertEqual(stored_status('社外製作','発注済'),'発注済')
        self.assertEqual(projected_status('部品購入','発注済',False),'発注済')
    def test_direct_completion_protects_legacy_start(self):
        with self.c:
            self.c.execute("UPDATE procurements SET status='未手配' WHERE id=1")
            self.c.execute("UPDATE mes_work_order_operations SET work_state='未着手' WHERE id=11")
        self.complete(11)
        self.assertEqual(completed_manufacturing_ids(self.c),{1})
        self.assertEqual(self.c.execute('SELECT status FROM procurements WHERE id=1').fetchone()[0],'発注済')
