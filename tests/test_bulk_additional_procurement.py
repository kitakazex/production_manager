import unittest
import test_bulk_procurement_edit as fixture
from bulk_additional_procurement import bulk_source, register_bulk_addition, list_bulk_additions
from bulk_procurement_orders import supply_list_rows, cancel_bulk_order, preview_cancellation, ensure_bulk_orders
from bulk_progress_view import bulk_progress_view

class BulkAdditionTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.EditTests('test_replace_and_preserve'); self.f.setUp()
        self.addCleanup(self.f.doCleanups); self.c=self.f.c
    def add(self, **changes):
        kw=dict(bulk_order_id=1,quantity=3,reason='部品紛失',proposer='起案',approver='承認',remarks='2001 / ID-001',source_step_ids=[10],expected=bulk_source(self.c,1))
        kw.update(changes)
        return register_bulk_addition(self.c,**kw)
    def test_no_demand_change(self):
        tables=('production_orders','parts','procurements','bulk_procurement_demands','bulk_procurement_orders')
        before={t:self.c.execute('SELECT * FROM '+t).fetchall() for t in tables}
        self.add(); self.add(quantity=2,remarks='')
        for t in tables: self.assertEqual(before[t],self.c.execute('SELECT * FROM '+t).fetchall())
        self.assertEqual([r['quantity'] for r in list_bulk_additions(self.c,1)],[3,2])
    def test_projection(self):
        self.add(); rows=supply_list_rows(self.c,[]); self.assertEqual((rows[0]['quantity'],rows[0]['additional_quantity']),(6,3))
        orders,covered=bulk_progress_view(self.c); self.assertEqual(orders[0]['additions'][0]['remarks'],'2001 / ID-001'); self.assertEqual(set(covered),{1,4})
    def test_required(self):
        for kw in (dict(reason=''),dict(proposer=' '),dict(approver=''),dict(quantity=0),dict(source_step_ids=[999])):
            with self.assertRaises(ValueError): self.add(**kw)
        self.assertEqual(list_bulk_additions(self.c,1),[])
    def test_edit_preserves_addition(self):
        self.add(); before=list_bulk_additions(self.c,1); self.f.edit(self.f.pick(1,5)); self.assertEqual(before,list_bulk_additions(self.c,1))
    def test_cancel_guard(self):
        self.add(); before=preview_cancellation(self.c,1)
        with self.assertRaises(ValueError): cancel_bulk_order(self.c,1,'取消',before)
        self.assertEqual(before,preview_cancellation(self.c,1)); self.assertEqual(len(list_bulk_additions(self.c,1)),1)
    def test_stale_and_cancelled(self):
        expected=bulk_source(self.c,1); self.f.edit(self.f.pick(1,5))
        with self.assertRaises(ValueError): self.add(expected=expected)
        cancel_bulk_order(self.c,1,'取消',preview_cancellation(self.c,1))
        with self.assertRaises(ValueError): self.add(expected=expected)
    def test_schema_repeat(self):
        self.add(); ensure_bulk_orders(self.c); self.assertEqual(len(list_bulk_additions(self.c,1)),1)
        self.assertEqual(self.c.execute('PRAGMA foreign_key_check').fetchall(),[])
