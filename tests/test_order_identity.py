import sqlite3
import unittest
from test_db_fixture import make_test_db
from order_identity import validate_identity
from assembly_plan_expansion import preview_bulk_assembly, apply_bulk_assembly, AssemblyExpansionError

class OrderIdentityTests(unittest.TestCase):
    def setUp(self):
        self.c=make_test_db(row_factory=sqlite3.Row)
        self.addCleanup(self.c.close)
    def change(self, rid, **changes):
        old=self.c.execute('SELECT * FROM production_orders WHERE id=?',(rid,)).fetchone()
        data={**dict(old), **changes, '_updated_at':'now'}
        with self.c:
            validate_identity(self.c,old,data)
            self.c.execute('UPDATE production_orders SET production_no=?,series=?,assembly_process=? WHERE id=?',(data['production_no'],data['series'],data['assembly_process'],rid))
    def test_rename_group_preserves_children_links(self):
        parts=list(map(tuple,self.c.execute('SELECT * FROM parts')))
        links=list(map(tuple,self.c.execute('SELECT * FROM assembly_plan_master_links')))
        self.change(1,production_no='NEW')
        self.assertEqual([r[0] for r in self.c.execute('SELECT id FROM production_orders WHERE production_no="NEW" ORDER BY id')],[1,2])
        self.assertEqual(parts,list(map(tuple,self.c.execute('SELECT * FROM parts'))))
        self.assertEqual(links,list(map(tuple,self.c.execute('SELECT * FROM assembly_plan_master_links'))))
    def test_rename_collision(self):
        with self.assertRaises(ValueError): self.change(1,production_no='2003')
    def test_machine_change_unlinked(self):
        self.change(3,series='OTHER',assembly_process='')
        self.assertEqual(self.c.execute('SELECT series,assembly_process FROM production_orders WHERE id=3').fetchone()[:],('OTHER',''))
    def test_machine_change_protected(self):
        with self.assertRaises(ValueError): self.change(1,series='OTHER')
    def test_unexpanded_expansion(self):
        self.change(3,assembly_process='')
        p=preview_bulk_assembly(self.c,'2003')
        self.assertFalse(p['unknown'])
        self.assertEqual(apply_bulk_assembly(self.c,[p])[:2],(1,1))
        self.assertEqual(self.c.execute('SELECT assembly_process FROM production_orders WHERE id=3').fetchone()[0],'ID-001')
        self.assertEqual(len(preview_bulk_assembly(self.c,'2003')['missing']),0)
        self.assertFalse(list(self.c.execute('PRAGMA foreign_key_check')))
    def test_unexpanded_with_parts_rejected(self):
        self.change(3,assembly_process='')
        with self.c: self.c.execute("INSERT INTO parts(production_order_id,part_no,created_at,updated_at) VALUES(3,'X','now','now')")
        with self.assertRaises(AssemblyExpansionError): preview_bulk_assembly(self.c,'2003')
    def test_unexpanded_cannot_coexist(self):
        with self.assertRaises(ValueError): validate_identity(self.c,None,dict(series='TEST-MODEL',production_no='2001',assembly_process=''))
    def test_rename_updates_current_bulk_demand(self):
        from bulk_procurement_orders import ensure_bulk_orders
        ensure_bulk_orders(self.c)
        with self.c:
            self.c.execute("INSERT INTO bulk_procurement_orders(id,order_no,part_no,quantity,earliest_start,planned_start,planned_due,duration,minimum_quantity,route_json) VALUES(1,'BULK','TEST-PART',2,'2026-01-01','2026-01-01','2026-01-02',1,1,'[]')")
            self.c.execute("INSERT INTO bulk_procurement_demands VALUES(1,1,'2001','ID-001',2,'2026-01-02')")
        self.change(1,production_no='NEW')
        self.assertEqual(self.c.execute('SELECT production_no FROM bulk_procurement_demands').fetchone()[0],'NEW')
    def test_unexpanded_dates_rejected(self):
        with self.assertRaises(ValueError): self.change(3,assembly_process='',assembly_start_date='2026-12-01')
