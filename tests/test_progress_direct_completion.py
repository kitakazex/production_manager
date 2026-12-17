import unittest
import sqlite3
from work_orders import create_work_order_tables, register_work_order
from work_order_operations import create_work_order_operation_tables, register_order_operation, WorkOrderOperationError
from work_order_quantities import create_work_order_quantity_tables, quantity_totals, WorkOrderQuantityError
from work_order_handoffs import create_work_order_handoff_tables, handoff_total
from work_order_deliveries import create_work_order_delivery_tables
from work_order_issue import ensure_issue_schema
from work_order_sources import ensure_work_order_sources
from progress_direct_completion import complete_unstarted_operation

class DirectCompletionTests(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(':memory:')
        self.addCleanup(self.c.close)
        for create in (create_work_order_tables,create_work_order_operation_tables,create_work_order_quantity_tables,create_work_order_handoff_tables,create_work_order_delivery_tables,ensure_issue_schema,ensure_work_order_sources):
            create(self.c)
        oid=register_work_order(self.c,'TEST','P',2)
        self.a,self.b=[register_order_operation(self.c,oid,i,'加工','社内','工場') for i in (10,20)]
    def state(self,op):
        return self.c.execute('SELECT work_state,completed_on FROM mes_work_order_operations WHERE id=?',(op,)).fetchone()
    def complete(self,op,qty=2,good=2,handoff=0,day='2026-12-15'):
        complete_unstarted_operation(self.c,op,day,('2026-12-15',qty,good,qty-good,handoff))
    def test_direct_completion_and_handoff(self):
        self.complete(self.a,handoff=2)
        self.assertEqual(self.state(self.a),('完了','2026-12-15'))
        self.assertEqual(handoff_total(self.c,self.a),2)
        self.complete(self.b)
        self.assertEqual(quantity_totals(self.c,self.b),(2,2,0))
    def test_all_defective(self):
        self.complete(self.a,good=0)
        self.assertEqual(quantity_totals(self.c,self.a),(2,0,2))
        self.assertEqual(handoff_total(self.c,self.a),0)
    def test_invalid_quantity_rolls_back(self):
        with self.assertRaises(WorkOrderQuantityError): self.complete(self.a,qty=3)
        self.assertEqual(self.state(self.a),('未着手',None))
        self.assertEqual(quantity_totals(self.c,self.a),(0,0,0))
    def test_invalid_completion_rolls_back_handoff_and_quantity(self):
        with self.assertRaises(WorkOrderOperationError): self.complete(self.a,handoff=2,day='invalid')
        self.assertEqual(self.state(self.a),('未着手',None))
        self.assertEqual(quantity_totals(self.c,self.a),(0,0,0))
        self.assertEqual(handoff_total(self.c,self.a),0)
    def test_predecessor_protection(self):
        with self.assertRaises(WorkOrderOperationError): self.complete(self.b)
        self.assertEqual(self.state(self.b),('未着手',None))
    def test_no_duplicate(self):
        self.complete(self.a)
        with self.assertRaises(WorkOrderOperationError): self.complete(self.a)
        self.assertEqual(quantity_totals(self.c,self.a),(2,2,0))

    def test_completed_predecessor_without_handoff_blocks_start(self):
        from work_order_operations import order_operation_can_start, update_order_operation_state
        from work_order_quantities import available_input_quantity
        self.complete(self.a)
        self.assertFalse(order_operation_can_start(self.c,self.b))
        self.assertEqual(available_input_quantity(self.c,self.b),0)
        with self.assertRaises(WorkOrderOperationError):
            update_order_operation_state(self.c,self.b,'着手中')
        with self.assertRaises(WorkOrderOperationError): self.complete(self.b)
        self.assertEqual(self.state(self.b),('未着手',None))

    def test_partial_handoff_limits_input(self):
        from work_order_operations import order_operation_can_start, update_order_operation_state
        from work_order_quantities import available_input_quantity, register_quantity_record
        self.complete(self.a,handoff=1)
        self.assertTrue(order_operation_can_start(self.c,self.b))
        self.assertEqual(available_input_quantity(self.c,self.b),1)
        update_order_operation_state(self.c,self.b,'着手中')
        with self.assertRaises(WorkOrderQuantityError):
            register_quantity_record(self.c,self.b,'2026-12-15',2,2,0)
        register_quantity_record(self.c,self.b,'2026-12-15',1,0,1)
        self.assertEqual(available_input_quantity(self.c,self.b),0)

    def test_legacy_started_without_handoff_cannot_add_quantity(self):
        from work_order_quantities import register_quantity_record
        self.complete(self.a)
        with self.c:
            self.c.execute("UPDATE mes_work_order_operations SET work_state='着手中' WHERE id=?",(self.b,))
        with self.assertRaises(WorkOrderQuantityError):
            register_quantity_record(self.c,self.b,'2026-12-15',1,1,0)
