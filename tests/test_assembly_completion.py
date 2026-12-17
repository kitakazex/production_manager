import sqlite3
import unittest
from types import SimpleNamespace
from test_additional_procurement_schema import database_class
from assembly_actuals import update_assembly_state
from assembly_completion import preview_completion, guard_plan_state
from assembly_supply_actuals import supply_records, update_supply_stage

class CompletionTests(unittest.TestCase):
    def setUp(self):
        cls=database_class()
        self.db=cls.__new__(cls)
        self.c=self.db.conn=sqlite3.connect(':memory:')
        self.c.row_factory=sqlite3.Row
        self.addCleanup(self.c.close)
        self.db.create_schema()
        self.c.executescript("""
        INSERT INTO assembly_process_masters(id,series,assembly_process,process_order,assembly_kind,created_at,updated_at)
            VALUES(1,'M','s',10,'Sub Assy','t','t'),(2,'M','a',20,'Assy','t','t');
        UPDATE assembly_process_masters SET supply_to_master_id=2 WHERE id=1;
        INSERT INTO production_orders(id,series,production_no,assembly_process,state,created_at,updated_at)
            VALUES(1,'M','A','ID-001','計画','t','t'),(2,'M','A','ID-002','計画','t','t'),
            (3,'M','B','ID-001','計画','t','t'),(4,'M','B','ID-002','計画','t','t');
        INSERT INTO parts(id,production_order_id,part_no,quantity,created_at,updated_at)
            VALUES(1,1,'SUB-P',2,'t','t'),(2,2,'ASSY-P',3,'t','t'),(3,4,'OTHER',1,'t','t');
        INSERT INTO procurements(id,part_id,process_order,status,created_at,updated_at)
            VALUES(1,1,10,'納入済','t','t'),(2,2,10,'入庫済','t','t'),(3,3,10,'納入済','t','t');
        """)
        self.admin=SimpleNamespace(enabled=True)
    def state(self,oid): return self.c.execute('SELECT state FROM production_orders WHERE id=?',(oid,)).fetchone()[0]
    def status(self,pid): return self.c.execute('SELECT status FROM procurements WHERE id=?',(pid,)).fetchone()[0]
    def test_explicit_deeming_all_and_isolation(self):
        items=preview_completion(self.c,2)
        self.assertEqual({(i.kind,i.id) for i in items},{('proc',1),('proc',2),('sub',1)})
        self.assertTrue(all(not i.error for i in items))
        with self.assertRaises(ValueError): update_assembly_state(self.c,2,'計画','完了')
        self.assertEqual(self.state(1),'計画'); self.assertEqual(self.status(1),'納入済')
        update_assembly_state(self.c,2,'計画','完了',approved=items)
        self.assertEqual([self.state(i) for i in (1,2,3,4)],['完了','完了','計画','計画'])
        self.assertEqual([self.status(i) for i in (1,2,3)],['出庫済','出庫済','納入済'])
        self.assertEqual(supply_records(self.c),{1:(2,'出庫済')})
        self.assertEqual(self.c.execute('SELECT count(*) FROM assembly_deemed_issue_history').fetchone()[0],4)
        self.assertEqual(self.c.execute('SELECT count(*) FROM mes_work_order_quantity_records').fetchone()[0],0)
        self.assertEqual(self.c.execute('SELECT count(*) FROM mes_work_order_deliveries').fetchone()[0],0)
    def test_block_and_stale(self):
        items=preview_completion(self.c,2)
        with self.c: self.c.execute("UPDATE procurements SET status='出庫準備' WHERE id=2")
        with self.assertRaises(ValueError): update_assembly_state(self.c,2,'計画','完了',approved=items)
        with self.c: self.c.execute("UPDATE procurements SET status='未手配' WHERE id=2")
        items=preview_completion(self.c,2)
        self.assertTrue(any(i.error for i in items))
        with self.assertRaises(ValueError): update_assembly_state(self.c,2,'計画','完了',approved=items)
        self.assertEqual(self.state(1),'計画'); self.assertEqual(supply_records(self.c),{})
    def test_rollback_order(self):
        update_assembly_state(self.c,2,'計画','完了',approved=preview_completion(self.c,2))
        with self.assertRaises(ValueError): update_assembly_state(self.c,2,'完了','進行中')
        with self.assertRaises(ValueError): update_supply_stage(self.c,1,'出庫済','入庫済',mode=self.admin)
        with self.assertRaises(sqlite3.IntegrityError):
            with self.c: self.c.execute("UPDATE procurements SET status='入庫済' WHERE id=2")
        update_assembly_state(self.c,2,'完了','進行中',mode=self.admin)
        self.assertEqual(self.status(2),'出庫済')
        update_supply_stage(self.c,1,'出庫済','納入前',mode=self.admin)
        update_assembly_state(self.c,1,'完了','計画',mode=self.admin)
        self.assertEqual(self.state(1),'計画')
    def test_atomic_write_failure(self):
        items=preview_completion(self.c,2)
        self.c.execute("""CREATE TRIGGER fail_assy BEFORE UPDATE OF state ON production_orders
            WHEN OLD.id=2 BEGIN SELECT RAISE(ABORT,'test'); END""")
        with self.assertRaises(sqlite3.IntegrityError): update_assembly_state(self.c,2,'計画','完了',approved=items)
        self.assertEqual(self.status(1),'納入済'); self.assertEqual(self.state(1),'計画')
        self.assertEqual(supply_records(self.c),{})
        self.assertEqual(self.c.execute('SELECT count(*) FROM assembly_deemed_issue_history').fetchone()[0],0)
    def test_plan_guard(self):
        for old,new in [('計画','完了'),('完了','計画'),(None,'完了')]:
            with self.assertRaises(ValueError): guard_plan_state(self.c,old,new)
        guard_plan_state(self.c,'完了','完了')
    def test_missing_source(self):
        with self.c:
            self.c.execute('DELETE FROM production_orders WHERE id=1')
        self.assertTrue(any(i.kind=='missing' and i.error for i in preview_completion(self.c,2)))

    def test_linked_full_quantity_route(self):
        from work_order_sources import SourceKey, read_source
        from work_order_issue import issue_from_supply
        from progress_direct_completion import complete_unstarted_operation
        from work_order_deliveries import register_delivery
        with self.c:
            self.c.execute("INSERT INTO vendor_masters(vendor_code,vendor_name,owner_kind,created_at,updated_at) VALUES('V','作業区','社内','t','t')")
            self.c.execute("UPDATE procurements SET status='未手配',procurement_type='社内製作',processing_details='加工',vendor='作業区',planned_start_date='2026-12-10',due_date='2026-12-12' WHERE id=2")
        key=SourceKey('individual',2)
        wid=issue_from_supply(self.c,key,read_source(self.c,key),'WO-C',3)
        oid=self.c.execute('SELECT id FROM mes_work_order_operations WHERE work_order_id=?',(wid,)).fetchone()[0]
        blocked=preview_completion(self.c,2)
        self.assertTrue(any(i.error for i in blocked))
        complete_unstarted_operation(self.c,oid,'2026-12-15',('2026-12-15',3,3,0,0))
        self.assertTrue(any(i.error for i in preview_completion(self.c,2)))
        register_delivery(self.c,wid,'2026-12-15',3)
        items=preview_completion(self.c,2)
        self.assertFalse(any(i.error for i in items),items)
        update_assembly_state(self.c,2,'計画','完了',approved=items)
        self.assertEqual(self.status(2),'出庫済')
        self.assertEqual(self.c.execute('SELECT sum(delivered_qty) FROM mes_work_order_deliveries').fetchone()[0],3)

    def test_already_issued_no_deeming(self):
        update_assembly_state(self.c,1,'計画','完了',approved=preview_completion(self.c,1))
        update_supply_stage(self.c,1,'納入前','出庫済')
        with self.c: self.c.execute("UPDATE procurements SET status='出庫済' WHERE id=2")
        self.assertEqual(preview_completion(self.c,2),())
        n=self.c.execute('SELECT count(*) FROM assembly_deemed_issue_history').fetchone()[0]
        update_assembly_state(self.c,2,'計画','完了')
        self.assertEqual(self.c.execute('SELECT count(*) FROM assembly_deemed_issue_history').fetchone()[0],n)

    def test_procurement_archive_guard(self):
        from work_order_issue import guard_archive_scope
        update_assembly_state(self.c,2,'計画','完了',approved=preview_completion(self.c,2))
        for scope in ('orders','parts','procurements'):
            with self.assertRaises(ValueError): guard_archive_scope(self.c,scope)
