import unittest
import sqlite3
import test_work_order_issue as fixture
from work_order_sources import SourceKey, read_source
from work_order_issue import issue_batch, issued_quantity
from work_order_management import order_snapshot, update_order, delete_order, quantity_limit
from work_order_quantities import create_work_order_quantity_tables
from work_order_handoffs import create_work_order_handoff_tables
from work_order_deliveries import create_work_order_delivery_tables

class ManagementTests(unittest.TestCase):
    def setUp(self):
        f=fixture.IssueTests('test_four_types'); f.setUp(); self.addCleanup(f.doCleanups); self.f=f; self.c=f.c
        for init in (create_work_order_quantity_tables,create_work_order_handoff_tables,create_work_order_delivery_tables): init(self.c)
        self.k=SourceKey('bulk',1)
    def test_edit_delete(self):
        oid=self.f.issue(self.k,'a',2)
        update_order(self.c,oid,order_snapshot(self.c,oid),'b',4,'2026-12-12','note')
        self.assertEqual(issued_quantity(self.c,self.k),4)
        delete_order(self.c,oid,order_snapshot(self.c,oid))
        self.assertEqual(issued_quantity(self.c,self.k),0)
        self.assertEqual(self.c.execute('PRAGMA foreign_key_check').fetchall(),[])
    def test_limit(self):
        oid=self.f.issue(self.k,'a',2); self.f.issue(self.k,'b',4)
        with self.assertRaises(ValueError): update_order(self.c,oid,order_snapshot(self.c,oid),'a',3,'','')
        self.assertEqual(issued_quantity(self.c,self.k),6)
    def test_execution_protection(self):
        oid=self.f.issue(self.k,'a',2)
        with self.c: self.c.execute("UPDATE mes_work_order_operations SET work_state='着手中' WHERE work_order_id=?",(oid,))
        with self.assertRaises(ValueError): delete_order(self.c,oid,order_snapshot(self.c,oid))
        with self.assertRaises(ValueError): update_order(self.c,oid,order_snapshot(self.c,oid),'a',3,'','')
        update_order(self.c,oid,order_snapshot(self.c,oid),'a',2,'','note')
    def test_batch(self):
        k2=SourceKey('individual',2)
        ids=issue_batch(self.c,[(self.k,read_source(self.c,self.k),'a',1,''),(k2,read_source(self.c,k2),'b',1,'')]); self.assertEqual(len(ids),2)
    def test_batch_rollback(self):
        k2=SourceKey('individual',2)
        with self.assertRaises(sqlite3.IntegrityError): issue_batch(self.c,[(self.k,read_source(self.c,self.k),'a',1,''),(k2,read_source(self.c,k2),'a',1,'')])
        self.assertEqual(issued_quantity(self.c,self.k),0)
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM mes_work_orders').fetchone()[0],0)

    def test_quantity_limit_split_and_delete(self):
        oid=self.f.issue(self.k,'a',2); other=self.f.issue(self.k,'b',3)
        self.assertEqual(quantity_limit(self.c,oid),3)
        delete_order(self.c,other,order_snapshot(self.c,other))
        self.assertEqual(quantity_limit(self.c,oid),6)
    def test_metadata_with_execution(self):
        oid=self.f.issue(self.k,'a',2)
        with self.c: self.c.execute("UPDATE mes_work_order_operations SET work_state='着手中' WHERE work_order_id=?",(oid,))
        update_order(self.c,oid,order_snapshot(self.c,oid),'renamed',2,'2026-12-20','corrected')
        self.assertEqual(tuple(self.c.execute('SELECT work_order_no,planned_quantity,required_date,notes FROM mes_work_orders WHERE id=?',(oid,)).fetchone()),('renamed',2,'2026-12-20','corrected'))
    def test_standalone_limit_unknown(self):
        from work_orders import register_work_order
        oid=register_work_order(self.c,'standalone','P-200',2)
        self.assertIsNone(quantity_limit(self.c,oid))
    def test_limit_uses_link_not_snapshot(self):
        oid=self.f.issue(self.k,'a',2)
        with self.c: self.c.execute("UPDATE mes_work_order_sources SET snapshot_json='{}' WHERE work_order_id=?",(oid,))
        self.assertEqual(quantity_limit(self.c,oid),6)
        with self.assertRaises(ValueError): update_order(self.c,oid,order_snapshot(self.c,oid),'a',7,'','')
