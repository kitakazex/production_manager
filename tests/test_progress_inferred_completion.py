import sqlite3
import unittest
from work_orders import create_work_order_tables, register_work_order
from work_order_operations import create_work_order_operation_tables, register_order_operation, WorkOrderOperationError, update_order_operation_state, order_operation_can_start
from work_order_quantities import create_work_order_quantity_tables, quantity_totals, register_quantity_record, WorkOrderQuantityError
from work_order_handoffs import create_work_order_handoff_tables, handoff_total
from work_order_deliveries import create_work_order_delivery_tables
from work_order_issue import ensure_issue_schema
from work_order_sources import ensure_work_order_sources
from progress_direct_completion import complete_unstarted_operation
from progress_inferred_completion import plan_inference, completion_limit, inference_label

DAY='2026-12-15'

class InferenceTests(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(':memory:')
        self.addCleanup(self.c.close)
        for create in (create_work_order_tables,create_work_order_operation_tables,create_work_order_quantity_tables,create_work_order_handoff_tables,create_work_order_delivery_tables,ensure_issue_schema,ensure_work_order_sources):
            create(self.c)
        oid=register_work_order(self.c,'TEST','P',10)
        self.a,self.b,self.d=[register_order_operation(self.c,oid,i,'加工','社内','工場') for i in (10,20,30)]
    def state(self,op):
        return self.c.execute('SELECT work_state FROM mes_work_order_operations WHERE id=?',(op,)).fetchone()[0]
    def complete(self,op,qty=10,good=None,handoff=0,plan=None):
        good=qty if good is None else good
        complete_unstarted_operation(self.c,op,DAY,(DAY,qty,good,qty-good,handoff),inference_plan=plan)
    def test_full_chain(self):
        self.assertFalse(order_operation_can_start(self.c,self.d))
        self.assertEqual(completion_limit(self.c,self.d),10)
        plan=plan_inference(self.c,self.d,10,DAY)
        self.complete(self.d,plan=plan)
        for op in (self.a,self.b,self.d):
            self.assertEqual(quantity_totals(self.c,op),(10,10,0)); self.assertEqual(self.state(op),'完了')
        self.assertEqual(handoff_total(self.c,self.a),10); self.assertEqual(handoff_total(self.c,self.b),10)
        self.assertEqual(self.c.execute('SELECT count(*) FROM mes_inferred_completion_records').fetchone()[0],6)
        rid=self.c.execute('SELECT id FROM mes_work_order_quantity_records WHERE operation_id=?',(self.a,)).fetchone()[0]
        self.assertIn('見なし',inference_label(self.c,'quantity',rid))
    def test_partial_only(self):
        self.complete(self.d,qty=4,plan=plan_inference(self.c,self.d,4,DAY))
        for op in (self.a,self.b):
            self.assertEqual(quantity_totals(self.c,op),(4,4,0)); self.assertEqual(handoff_total(self.c,op),4); self.assertEqual(self.state(op),'着手中')
    def test_preserve_existing(self):
        update_order_operation_state(self.c,self.a,'着手中')
        rid=register_quantity_record(self.c,self.a,DAY,4,3,1,2)
        self.assertEqual(completion_limit(self.c,self.b),9)
        self.complete(self.b,qty=5,plan=plan_inference(self.c,self.b,5,DAY))
        self.assertEqual(quantity_totals(self.c,self.a),(6,5,1))
        self.assertEqual(handoff_total(self.c,self.a),5)
        self.assertEqual(self.c.execute('SELECT processed_qty,good_qty,defective_qty FROM mes_work_order_quantity_records WHERE id=?',(rid,)).fetchone(),(4,3,1))
        self.assertFalse(inference_label(self.c,'quantity',rid))
    def test_completed_shortage_rejected(self):
        self.complete(self.a,good=8,handoff=8)
        with self.assertRaises(WorkOrderOperationError): plan_inference(self.c,self.b,9,DAY)
    def test_completed_existing_goods_can_handoff(self):
        self.complete(self.a,good=8,handoff=0)
        self.complete(self.b,qty=8,plan=plan_inference(self.c,self.b,8,DAY))
        self.assertEqual(quantity_totals(self.c,self.a),(10,8,2)); self.assertEqual(handoff_total(self.c,self.a),8)
    def test_stop_protection(self):
        update_order_operation_state(self.c,self.a,'着手中'); update_order_operation_state(self.c,self.a,'トラブル／停止中')
        with self.assertRaises(WorkOrderOperationError): plan_inference(self.c,self.b,1,DAY)
    def test_rollback(self):
        plan=plan_inference(self.c,self.d,10,DAY)
        with self.assertRaises(WorkOrderQuantityError): self.complete(self.d,good=11,plan=plan)
        for op in (self.a,self.b,self.d):
            self.assertEqual(quantity_totals(self.c,op),(0,0,0)); self.assertEqual(self.state(op),'未着手')
        self.assertFalse(self.c.execute("SELECT 1 FROM sqlite_master WHERE name='mes_inferred_completion_records'").fetchone())
    def test_changed_plan_rejected(self):
        plan=plan_inference(self.c,self.b,10,DAY)
        update_order_operation_state(self.c,self.a,'着手中'); register_quantity_record(self.c,self.a,DAY,1,1,0,1)
        with self.assertRaises(WorkOrderOperationError): self.complete(self.b,plan=plan)
        self.assertEqual(quantity_totals(self.c,self.a),(1,1,0)); self.assertEqual(self.state(self.b),'未着手')
