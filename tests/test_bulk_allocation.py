import unittest
import sqlite3
from types import SimpleNamespace
import test_work_order_issue as issue_fixture
from work_order_sources import SourceKey
from work_order_deliveries import create_work_order_delivery_tables,register_delivery,update_delivery,delete_delivery
from work_order_quantities import create_work_order_quantity_tables
from work_order_handoffs import create_work_order_handoff_tables
from progress_direct_completion import complete_unstarted_operation
from bulk_allocation import ensure_allocation_schema,allocation_snapshot,register_allocation,cancel_allocation,allocation_index,AllocationError

class AllocationTests(unittest.TestCase):
    def setUp(self):
        self.f=issue_fixture.IssueTests('test_four_types');self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.c=self.f.c
        for create in (create_work_order_quantity_tables,create_work_order_handoff_tables,create_work_order_delivery_tables,ensure_allocation_schema): create(self.c)
        self.wid=self.f.issue(SourceKey('bulk',1))
        oid=self.c.execute('SELECT id FROM mes_work_order_operations WHERE work_order_id=?',(self.wid,)).fetchone()[0]
        complete_unstarted_operation(self.c,oid,'2026-12-15',('2026-12-15',6,6,0,0))
        self.delivery=register_delivery(self.c,self.wid,'2026-12-15',4)
        self.demands=allocation_snapshot(self.c,1)[2]
        self.a,self.b=self.demands[0][0],self.demands[1][0]
        self.admin=SimpleNamespace(enabled=True)
    def allocate(self,pid,qty):
        return register_allocation(self.c,1,self.wid,pid,qty,expected=allocation_snapshot(self.c,1))
    def test_partial_and_cap(self):
        a=self.allocate(self.a,2)
        self.assertEqual(allocation_index(self.c),{self.a:2})
        self.allocate(self.b,2)
        with self.assertRaises(AllocationError): self.allocate(self.b,1)
        self.assertEqual(sum(allocation_index(self.c).values()),4)
        self.assertEqual(self.c.execute('SELECT count(*) FROM bulk_allocations').fetchone()[0],2)
    def test_stale_and_identity(self):
        snap=allocation_snapshot(self.c,1)
        self.allocate(self.a,1)
        with self.assertRaises(AllocationError): register_allocation(self.c,1,self.wid,self.b,1,expected=snap)
        with self.assertRaises(AllocationError): self.allocate(999,1)
        with self.assertRaises(AllocationError): self.allocate(self.b,0)
    def test_demand_cap_and_cancel(self):
        requested=next(d[3] for d in self.demands if d[0]==self.a)
        with self.assertRaises(AllocationError): self.allocate(self.a,requested+1)
        aid=self.allocate(self.a,1)
        row=self.c.execute('SELECT bulk_order_id,work_order_id,part_id,quantity,created_at FROM bulk_allocations WHERE id=?',(aid,)).fetchone()
        with self.assertRaises(AllocationError): cancel_allocation(self.c,aid,expected=row,reason='訂正',mode=None)
        cancel_allocation(self.c,aid,expected=row,reason='訂正',mode=self.admin)
        self.assertEqual(allocation_index(self.c),{})
        self.assertTrue(self.c.execute('SELECT cancelled_at FROM bulk_allocations WHERE id=?',(aid,)).fetchone()[0])
    def test_delivery_cannot_undercut(self):
        self.allocate(self.a,2);self.allocate(self.b,2)
        with self.assertRaises(sqlite3.IntegrityError): update_delivery(self.c,self.delivery,'2026-12-15',3)
        with self.assertRaises(sqlite3.IntegrityError): delete_delivery(self.c,self.delivery)
        self.assertEqual(self.c.execute('SELECT delivered_qty,deleted_at FROM mes_work_order_deliveries WHERE id=?',(self.delivery,)).fetchone()[:],(4,None))
    def test_protect_associated(self):
        self.allocate(self.a,1)
        for sql,args in [('DELETE FROM bulk_procurement_demands WHERE part_id=?',(self.a,)),
                         ('DELETE FROM parts WHERE id=?',(self.a,)),
                         ('UPDATE parts SET quantity=quantity+1 WHERE id=?',(self.a,))]:
            with self.assertRaises(sqlite3.IntegrityError),self.c: self.c.execute(sql,args)
    def test_cancel_after_assembly_complete_is_protected(self):
        aid=self.allocate(self.a,1)
        row=self.c.execute('SELECT bulk_order_id,work_order_id,part_id,quantity,created_at FROM bulk_allocations WHERE id=?',(aid,)).fetchone()
        with self.c:
            self.c.execute("UPDATE production_orders SET state='完了' WHERE id=(SELECT production_order_id FROM parts WHERE id=?)",(self.a,))
        with self.assertRaises(sqlite3.IntegrityError): cancel_allocation(self.c,aid,expected=row,reason='訂正',mode=self.admin)
        self.assertEqual(allocation_index(self.c),{self.a:1})

    def test_history_survives_reinitialization(self):
        aid=self.allocate(self.a,1)
        ensure_allocation_schema(self.c)
        self.assertEqual(allocation_index(self.c),{self.a:1})
        self.assertIsNotNone(self.c.execute('SELECT id FROM bulk_allocations WHERE id=?',(aid,)).fetchone())
