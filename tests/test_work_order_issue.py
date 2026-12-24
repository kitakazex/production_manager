import unittest
import sqlite3
import test_work_order_sources as fixture
from work_order_sources import SourceKey, SourceError, read_source, get_work_order_source
from work_order_issue import ensure_issue_schema, issue_from_supply, issued_quantity
from mes_route_planning import ensure_plan_columns

class IssueTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.SourceTests('test_four_types'); self.f.setUp(); self.addCleanup(self.f.doCleanups)
        self.c=self.f.c
        ensure_plan_columns(self.c); ensure_issue_schema(self.c)
        with self.c:
            self.c.execute("CREATE TABLE vendor_masters(vendor_code TEXT, vendor_name TEXT, owner_kind TEXT)")
            self.c.execute("INSERT INTO vendor_masters VALUES('A','作業区A','社外'),('B','会社B','社内')")
            self.c.execute("UPDATE procurements SET procurement_type='社内製作', vendor='作業区A', planned_start_date='2026-12-10',due_date='2026-12-12'")
            import json
            raw=json.loads(self.c.execute('SELECT route_json FROM bulk_procurement_orders WHERE id=1').fetchone()[0])
            for step in raw[2]:
                step[1]='社内製作'; step[3]='作業区A'
            self.c.execute('UPDATE bulk_procurement_orders SET route_json=? WHERE id=1',(json.dumps(raw,ensure_ascii=False),))
    def issue(self,key,no='WO-1',qty=None):
        source=read_source(self.c,key)
        return issue_from_supply(self.c,key,source,no,source['quantity'] if qty is None else qty)
    def legacy_issue(self,key,no='WO-1',qty=1):
        # Reproduce pre-C2 records using the original issuance validations.
        from unittest.mock import patch
        with patch('work_order_issue.validate_single_issue'):
            return self.issue(key,no,qty)
    def test_four_types(self):
        keys=[SourceKey('individual',2),SourceKey('individual_additional',1,self.f.add_ind()),SourceKey('bulk',1),SourceKey('bulk_additional',self.f.add_bulk())]
        with self.c: self.c.execute("UPDATE procurements SET planned_start_date='2026-12-13',due_date='2026-12-14' WHERE is_additional=1")
        for i,k in enumerate(keys):
            oid=self.issue(k,str(i)); self.assertEqual(get_work_order_source(self.c,oid),read_source(self.c,k))
            self.assertEqual(issued_quantity(self.c,k),read_source(self.c,k)['quantity'])
            row=self.c.execute('SELECT work_state,completed_on,planned_start_date,planned_finish_date FROM mes_work_order_operations WHERE work_order_id=?',(oid,)).fetchone()
            self.assertEqual(tuple(row[:2]),('未着手',None))
            self.assertEqual(tuple(row[2:]),('2026-12-10','2026-12-12') if i==0 else ('2026-12-13','2026-12-14') if i==1 else (None,None))
        self.assertEqual(self.c.execute('PRAGMA foreign_key_check').fetchall(),[])
    def test_split_and_limit(self):
        k=SourceKey('bulk',1)
        with self.assertRaisesRegex(SourceError,'分割発行'): self.issue(k,'a',2)
        self.assertEqual(issued_quantity(self.c,k),0)
        self.issue(k,'b',6)
        self.assertEqual(issued_quantity(self.c,k),6)
        with self.assertRaises(SourceError): self.issue(k,'c')
    def test_ambiguous(self):
        k=SourceKey('individual',2)
        with self.c: self.c.execute("UPDATE procurements SET procurement_type='材料' WHERE part_id=2")
        with self.assertRaises(SourceError): self.issue(k)
        self.assertEqual(self.c.execute('SELECT count(*) FROM mes_work_orders').fetchone()[0],0)
    def test_stale(self):
        k=SourceKey('individual',2); expected=read_source(self.c,k)
        with self.c: self.c.execute('UPDATE parts SET quantity=2 WHERE id=2')
        with self.assertRaises(SourceError): issue_from_supply(self.c,k,expected,'a',1)
    def test_rollback(self):
        self.c.execute("CREATE TRIGGER fail_operation BEFORE INSERT ON mes_work_order_operations BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(sqlite3.IntegrityError): self.issue(SourceKey('individual',2))
        for t in ('mes_work_orders','mes_work_order_sources','mes_work_order_operations','mes_work_order_operation_sources'):
            self.assertEqual(self.c.execute('SELECT count(*) FROM '+t).fetchone()[0],0)
    def test_source_protected(self):
        self.issue(SourceKey('individual',2))
        with self.assertRaises(sqlite3.IntegrityError), self.c: self.c.execute('DELETE FROM procurements WHERE part_id=2')
    def test_no_supply_changes(self):
        tables=('parts','production_orders','procurements','bulk_procurement_demands','bulk_procurement_orders','bulk_procurement_additions')
        before={t:self.c.execute('SELECT * FROM '+t).fetchall() for t in tables}
        self.issue(SourceKey('bulk',1))
        for t in tables: self.assertEqual(before[t],self.c.execute('SELECT * FROM '+t).fetchall())

    def test_choices_explicit(self):
        from work_order_issue import supply_choices
        route=self.f.add_ind(); add=self.f.add_bulk()
        individual=supply_choices(self.c,1)
        self.assertEqual([r[0] for r in individual],[SourceKey('individual',1),SourceKey('individual_additional',1,route)])
        self.assertIsNotNone(individual[0][4]); self.assertTrue(individual[0][4])
        bulk=supply_choices(self.c,-1)
        self.assertEqual([r[0] for r in bulk],[SourceKey('bulk',1),SourceKey('bulk_additional',add)])
        self.assertEqual(bulk[0][2],6)
        self.issue(SourceKey('bulk',1),qty=6)
        self.assertTrue(supply_choices(self.c,-1)[0][4])

    def test_archive_guard(self):
        from work_order_issue import guard_archive_scope
        guard_archive_scope(self.c,'orders')
        self.issue(SourceKey('individual',2))
        for scope in ('orders','parts','procurements'):
            with self.assertRaises(SourceError): guard_archive_scope(self.c,scope)
        guard_archive_scope(self.c,'vendors')

    def test_issued_individual_blocks_bulk(self):
        from bulk_procurement_candidates import unavailable_requirements
        self.issue(SourceKey('individual',2))
        self.assertIn(2,unavailable_requirements(self.c))

    def test_canonical_mixed_route(self):
        k=SourceKey('individual',2)
        with self.c:
            self.c.execute("UPDATE procurements SET procurement_type='社外製作',vendor='会社B',processing_details='切断' WHERE part_id=2")
            for seq,kind,process,vendor in [(20,'社内製作','穴あけ','作業区A'),(30,'部品購入','','会社B')]:
                self.c.execute("INSERT INTO procurements(part_id,process_order,procurement_type,processing_details,vendor,created_at,updated_at,planned_start_date,due_date) VALUES(2,?,?,?,?, 't','t','2026-12-10','2026-12-12')",(seq,kind,process,vendor))
        before=read_source(self.c,k)
        oid=self.issue(k)
        actual=self.c.execute('SELECT process_order,process_name,owner_kind,owner_name,work_state FROM mes_work_order_operations WHERE work_order_id=? ORDER BY process_order',(oid,)).fetchall()
        self.assertEqual([tuple(r) for r in actual],[(10,'切断','社外','会社B','未着手'),(20,'穴あけ','社内','作業区A','未着手'),(30,'部品購入','社外','会社B','未着手')])
        self.assertEqual(read_source(self.c,k),before)
        self.assertEqual(get_work_order_source(self.c,oid),before)
        self.assertEqual(self.c.execute('SELECT count(*) FROM mes_work_order_operation_sources').fetchone()[0],3)

    def test_missing_master_preview_and_issue(self):
        from work_order_issue import supply_choices
        from issue_recovery import repair_steps
        k=SourceKey('individual',2)
        with self.c: self.c.execute("UPDATE procurements SET vendor='未知の担当' WHERE part_id=2")
        self.assertIn('マスタ未登録',supply_choices(self.c,2)[0][4])
        self.assertIn('マスタ未登録',repair_steps(k,read_source(self.c,k),conn=self.c)[0][1])
        with self.assertRaisesRegex(SourceError,'マスタ未登録'): self.issue(k)
        self.assertEqual(self.c.execute('SELECT count(*) FROM mes_work_orders').fetchone()[0],0)
        with self.c: self.c.execute("INSERT INTO vendor_masters VALUES('C','未知の担当','')")
        self.assertFalse(supply_choices(self.c,2)[0][4])
        self.issue(k)

    def test_legacy_requires_explicit_confirmation(self):
        k=SourceKey('individual',2)
        with self.c: self.c.execute("UPDATE procurements SET procurement_type='外注加工' WHERE part_id=2")
        before=read_source(self.c,k)
        with self.assertRaisesRegex(SourceError,'旧区分.*社外製作'): self.issue(k)
        self.assertEqual(read_source(self.c,k),before)

    def test_purchase_preserves_historical_process(self):
        k=SourceKey('individual',2)
        with self.c: self.c.execute("UPDATE procurements SET procurement_type='部品購入',processing_details='旧記録' WHERE part_id=2")
        before=read_source(self.c,k)
        oid=self.issue(k)
        self.assertEqual(self.c.execute('SELECT process_name FROM mes_work_order_operations WHERE work_order_id=?',(oid,)).fetchone()[0],'旧記録')
        self.assertEqual(read_source(self.c,k),before)

    def test_missing_manufacturing_process(self):
        k=SourceKey('individual',2)
        with self.c: self.c.execute("UPDATE procurements SET processing_details='' WHERE part_id=2")
        with self.assertRaisesRegex(SourceError,'加工内容未入力'): self.issue(k)

    def test_missing_vendor(self):
        k=SourceKey('individual',2)
        with self.c: self.c.execute("UPDATE procurements SET vendor='' WHERE part_id=2")
        with self.assertRaisesRegex(SourceError,'担当未設定'): self.issue(k)

    def test_full_issue_status_and_reissue_guard(self):
        from work_order_issue import supply_choices, FULLY_ISSUED, issue_status
        k=SourceKey('bulk',1)
        self.legacy_issue(k,'a',2)
        _,source,remaining,_,error=supply_choices(self.c,-1)[0]
        self.assertIn('追加発行不可',error)
        self.assertEqual(issue_status(source,remaining,error),error)
        with self.assertRaises(SourceError): self.issue(k,'b',4)
        self.legacy_issue(k,'b',4)
        _,source,remaining,_,error=supply_choices(self.c,-1)[0]
        self.assertEqual(remaining,0)
        self.assertEqual(error,FULLY_ISSUED)
        with self.assertRaisesRegex(SourceError,'全数発行済み'):
            self.issue(k,'c')
