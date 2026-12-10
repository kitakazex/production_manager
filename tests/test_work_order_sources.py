import unittest
import sqlite3
import test_bulk_procurement_edit as fixture
from work_orders import create_work_order_tables, register_work_order
from work_order_operations import create_work_order_operation_tables
from work_order_sources import (SourceKey, SourceError, ensure_work_order_sources, read_source, link_work_order, get_work_order_source)
from additional_procurement import register_additional_procurement
from bulk_additional_procurement import bulk_source, register_bulk_addition


class SourceTests(unittest.TestCase):
    def setUp(self):
        f=fixture.EditTests('test_replace_and_preserve'); f.setUp(); self.addCleanup(f.doCleanups)
        self.c=f.c
        create_work_order_tables(self.c); create_work_order_operation_tables(self.c)
        ensure_work_order_sources(self.c)
    def add_ind(self):
        return register_additional_procurement(self.c,part_id=1,quantity=3,reason='部品紛失',proposer='A',approver='B',source_step_ids=[1])
    def add_bulk(self):
        return register_bulk_addition(self.c,bulk_order_id=1,quantity=2,reason='部品紛失',proposer='A',approver='B',source_step_ids=[10],expected=bulk_source(self.c,1))
    def issue(self,key,no='WO-1'):
        s=read_source(self.c,key)
        with self.c:
            self.c.execute('BEGIN IMMEDIATE')
            oid=self.c.execute('INSERT INTO mes_work_orders(work_order_no,part_no,planned_quantity,created_at) VALUES(?,?,1,?)',(no,s['part_no'],'test')).lastrowid
            link_work_order(self.c,oid,key,s)
        return oid
    def test_four_types(self):
        route=self.add_ind(); aid=self.add_bulk()
        keys=[SourceKey('individual',2),SourceKey('individual_additional',1,route),SourceKey('bulk',1),SourceKey('bulk_additional',aid)]
        for i,k in enumerate(keys):
            oid=self.issue(k,str(i)); s=get_work_order_source(self.c,oid)
            self.assertEqual(s,read_source(self.c,k)); self.assertEqual(s['kind'],k.kind)
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM mes_work_order_sources').fetchone()[0],4)
    def test_covered_and_invalid(self):
        for k in (SourceKey('individual',1),SourceKey('individual_additional',1,999),SourceKey('bulk',999),SourceKey('bulk_additional',999)):
            with self.assertRaises(SourceError): read_source(self.c,k)
        with self.assertRaises(SourceError): SourceKey('bulk',1,2)
    def test_legacy_and_repeat_schema(self):
        oid=register_work_order(self.c,'legacy','TEST-PART',1)
        ensure_work_order_sources(self.c); self.assertIsNone(get_work_order_source(self.c,oid))
        self.assertEqual(self.c.execute('PRAGMA foreign_key_check').fetchall(),[])
    def test_snapshot_and_multiple_instructions(self):
        k=SourceKey('individual',2); a=self.issue(k,'A'); b=self.issue(k,'B')
        before=get_work_order_source(self.c,a)
        with self.c: self.c.execute("UPDATE procurements SET processing_details='changed' WHERE part_id=2")
        self.assertEqual(get_work_order_source(self.c,b),before)
        self.assertNotEqual(read_source(self.c,k),before)
    def test_stale_atomic(self):
        k=SourceKey('individual',2); s=read_source(self.c,k)
        with self.c: self.c.execute('UPDATE parts SET quantity=quantity+1 WHERE id=2')
        with self.assertRaises(SourceError), self.c:
            self.c.execute('BEGIN IMMEDIATE')
            oid=self.c.execute("INSERT INTO mes_work_orders(work_order_no,part_no,planned_quantity,created_at) VALUES('X',?,1,'t')",(s['part_no'],)).lastrowid
            link_work_order(self.c,oid,k,s)
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM mes_work_orders').fetchone()[0],0)
    def test_no_demand_write(self):
        aid=self.add_bulk(); tables=('parts','production_orders','procurements','bulk_procurement_demands','bulk_procurement_orders','bulk_procurement_additions')
        before={t:self.c.execute('SELECT * FROM '+t).fetchall() for t in tables}
        self.issue(SourceKey('bulk_additional',aid))
        for t in tables: self.assertEqual(before[t],self.c.execute('SELECT * FROM '+t).fetchall())
    def test_transaction_and_foreign_key(self):
        k=SourceKey('individual',2); oid=self.issue(k)
        with self.assertRaises(SourceError): link_work_order(self.c,oid,k,read_source(self.c,k))
        with self.assertRaises(sqlite3.IntegrityError),self.c: self.c.execute('DELETE FROM parts WHERE id=2')
        self.assertEqual(self.c.execute('PRAGMA foreign_key_check').fetchall(),[])
