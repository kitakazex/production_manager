import unittest
import sqlite3
from types import SimpleNamespace
import test_bulk_allocation as fixture
from bulk_allocation import allocation_snapshot,register_allocation,cancel_allocation,allocation_index,AllocationError
from bulk_issue import ensure_bulk_issue_schema,issue_snapshot,register_issue,cancel_issue,issue_index
from assembly_completion import _part_items
from assembly_attention import pending_parts

class BulkIssueTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.AllocationTests('test_partial_and_cap');self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.c=self.f.c
        ensure_bulk_issue_schema(self.c)
        self.a,self.b=self.f.a,self.f.b
        self.wid=self.f.wid
        self.admin=SimpleNamespace(enabled=True)
    def alloc(self,pid,qty):
        return register_allocation(self.c,1,self.wid,pid,qty,expected=allocation_snapshot(self.c,1))
    def ship(self,aid,qty,day='2026-12-16'):
        return register_issue(self.c,aid,day,qty,expected=issue_snapshot(self.c,aid))
    def test_partial_and_maximum(self):
        aid=self.alloc(self.a,2);bid=self.alloc(self.b,2)
        self.ship(aid,1);self.assertEqual(issue_index(self.c),{self.a:1})
        self.ship(aid,1);self.ship(bid,1)
        self.assertEqual(issue_index(self.c),{self.a:2,self.b:1})
        with self.assertRaises(AllocationError): self.ship(aid,1)
        self.assertEqual(allocation_index(self.c),{self.a:2,self.b:2})
    def test_stale_and_date_atomic(self):
        aid=self.alloc(self.a,2);snapshot=issue_snapshot(self.c,aid)
        self.ship(aid,1)
        with self.assertRaises(AllocationError): register_issue(self.c,aid,'2026-12-16',1,expected=snapshot)
        for day in ('2026-02-30','',None):
            with self.assertRaises(AllocationError): self.ship(aid,1,day)
        self.assertEqual(issue_index(self.c),{self.a:1})
    def test_cancel_sequence_and_history(self):
        aid=self.alloc(self.a,2); iid=self.ship(aid,1)
        allocation=self.c.execute('SELECT bulk_order_id,work_order_id,part_id,quantity,created_at FROM bulk_allocations WHERE id=?',(aid,)).fetchone()
        with self.assertRaises(sqlite3.IntegrityError): cancel_allocation(self.c,aid,expected=allocation,reason='訂正',mode=self.admin)
        old=self.c.execute('SELECT allocation_id,issued_on,quantity,created_at FROM bulk_allocation_issues WHERE id=?',(iid,)).fetchone()
        with self.assertRaises(AllocationError): cancel_issue(self.c,iid,expected=old,reason='訂正',mode=None)
        cancel_issue(self.c,iid,expected=old,reason='訂正',mode=self.admin)
        cancel_allocation(self.c,aid,expected=allocation,reason='訂正',mode=self.admin)
        self.assertEqual(issue_index(self.c),{})
        self.assertTrue(self.c.execute('SELECT cancelled_at FROM bulk_allocation_issues WHERE id=?',(iid,)).fetchone()[0])
    def test_protect_completed_and_incomplete(self):
        # A completion may consume full issue only; partial issue stays blocked.
        oid=self.c.execute('SELECT production_order_id FROM parts WHERE id=?',(self.a,)).fetchone()[0]
        required=self.c.execute('SELECT quantity FROM parts WHERE id=?',(self.a,)).fetchone()[0]
        aid=self.alloc(self.a,required)
        iid=self.ship(aid,1)
        self.assertTrue(any(x.kind=='part' and '不足' in x.error for x in _part_items(self.c,oid)))
        if required>1: self.ship(aid,required-1)
        self.assertFalse(any(x.kind=='part' and 'まとめ手配' in x.error for x in _part_items(self.c,oid)))
        old=self.c.execute('SELECT allocation_id,issued_on,quantity,created_at FROM bulk_allocation_issues WHERE id=?',(iid,)).fetchone()
        with self.c:self.c.execute("UPDATE production_orders SET state='完了' WHERE id=?",(oid,))
        with self.assertRaises(sqlite3.IntegrityError):cancel_issue(self.c,iid,expected=old,reason='訂正',mode=self.admin)
    def test_pending_late_detection_and_still_accessible(self):
        rows=[dict(part_id=self.a,order_id=1,part_no='P',part_name='x',quantity=2,procurement_id=None,route_id=0,process_order=None,procurement_status=None)]
        covered={self.a:{}}
        self.assertIn(1,pending_parts(rows,covered,{self.a:1}))
        self.assertEqual(pending_parts(rows,covered,{self.a:2}),{})
        self.assertIn(1,pending_parts(rows,covered,{self.a:2},include_issued=True))
    def test_extra_route_stays_independent(self):
        # A fulfilled normal bulk route must still inspect parallel additional routes.
        from additional_procurement import register_additional_procurement
        pid=self.a
        step=self.c.execute('SELECT id FROM procurements WHERE part_id=? AND is_additional=0',(pid,)).fetchone()[0]
        rid=register_additional_procurement(self.c,part_id=pid,quantity=1,reason='加工不良',proposer='a',approver='b',source_step_ids=[step])
        needed=self.c.execute('SELECT quantity FROM parts WHERE id=?',(pid,)).fetchone()[0]
        aid=self.alloc(pid,needed);self.ship(aid,needed)
        oid=self.c.execute('SELECT production_order_id FROM parts WHERE id=?',(pid,)).fetchone()[0]
        result=_part_items(self.c,oid)
        self.assertTrue(any('補充' in x.label and x.error for x in result))
        self.assertEqual(self.c.execute('SELECT status FROM procurements WHERE route_id=?',(rid,)).fetchone()[0],'未手配')
