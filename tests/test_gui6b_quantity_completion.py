import sqlite3
import unittest
from work_orders import create_work_order_tables, register_work_order
from work_order_operations import (create_work_order_operation_tables, register_order_operation,
    update_order_operation_state, WorkOrderOperationError)
from work_order_quantities import (create_work_order_quantity_tables, register_quantity_record,
    quantity_totals, delete_quantity_record, WorkOrderQuantityError)
from work_order_handoffs import (create_work_order_handoff_tables, handoff_total, received_total,
    register_handoff, WorkOrderHandoffError)
from work_order_deliveries import create_work_order_delivery_tables

class QuantityCompletionTests(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(':memory:')
        self.addCleanup(self.c.close)
        for create in (create_work_order_tables, create_work_order_operation_tables,
                       create_work_order_quantity_tables, create_work_order_handoff_tables,
                       create_work_order_delivery_tables):
            create(self.c)
        from work_order_issue import ensure_issue_schema
        from work_order_sources import ensure_work_order_sources
        ensure_issue_schema(self.c)
        ensure_work_order_sources(self.c)
        oid = register_work_order(self.c, 'TEST', 'P', 1)
        self.ops = [register_order_operation(self.c, oid, i, '加工', '社内', '工場') for i in (10,20,30)]
        update_order_operation_state(self.c, self.ops[0], '着手中')
    def state(self, op):
        return self.c.execute('SELECT work_state FROM mes_work_order_operations WHERE id=?',(op,)).fetchone()[0]
    def complete(self, op):
        update_order_operation_state(self.c, op, '完了', '2026-12-14', require_quantity=True, sync_procurement=True)
    def test_no_actual_cannot_complete(self):
        with self.assertRaisesRegex(WorkOrderOperationError,'数量実績'):
            self.complete(self.ops[0])
        self.assertEqual(self.state(self.ops[0]), '着手中')
    def test_all_defective_middle_operation(self):
        a,b,c = self.ops
        register_quantity_record(self.c,a,'2026-12-14',1,1,0,1)
        update_order_operation_state(self.c,b,'着手中')
        register_quantity_record(self.c,b,'2026-12-14',1,0,1,0)
        self.complete(b)
        self.assertEqual(quantity_totals(self.c,b),(1,0,1))
        self.assertEqual(handoff_total(self.c,b),0)
        self.assertEqual(received_total(self.c,c),0)
        self.assertEqual(self.state(b),'完了')
        self.assertEqual(quantity_totals(self.c,c),(0,0,0))
    def test_no_phantom_handoff(self):
        a=self.ops[0]
        register_quantity_record(self.c,a,'2026-12-14',1,0,1,0)
        with self.assertRaises(WorkOrderHandoffError):
            register_handoff(self.c,a,'2026-12-14',0)
        with self.assertRaises(WorkOrderHandoffError):
            register_handoff(self.c,a,'2026-12-14',1)
        self.assertEqual(handoff_total(self.c,a),0)
    def test_deleted_actual_cannot_complete(self):
        a=self.ops[0]
        rid=register_quantity_record(self.c,a,'2026-12-14',1,0,1)
        delete_quantity_record(self.c,rid)
        with self.assertRaises(WorkOrderOperationError): self.complete(a)
    def test_invalid_handoff_does_not_register(self):
        a=self.ops[0]
        with self.assertRaises(WorkOrderQuantityError):
            register_quantity_record(self.c,a,'2026-12-14',1,0,1,1)
        self.assertEqual(quantity_totals(self.c,a),(0,0,0))
