import sqlite3
import unittest
from test_db_fixture import make_test_db
from assembly_plan_expansion import preview_bulk_assembly, apply_bulk_assembly, AssemblyExpansionError, RESET_FIELDS

class BulkAssemblyTests(unittest.TestCase):
    def setUp(self):
        self.c=make_test_db(row_factory=sqlite3.Row)
        self.addCleanup(self.c.close)
    def test_force_preserves_children(self):
        p=preview_bulk_assembly(self.c,'2001',True)
        children=[tuple(r) for r in self.c.execute('SELECT * FROM parts')]
        procurements=[tuple(r) for r in self.c.execute('SELECT * FROM procurements')]
        self.assertEqual(apply_bulk_assembly(self.c,[p])[2],len(p['rows']))
        self.assertEqual(children,[tuple(r) for r in self.c.execute('SELECT * FROM parts')])
        self.assertEqual(procurements,[tuple(r) for r in self.c.execute('SELECT * FROM procurements')])
        for old in p['rows']:
            r=self.c.execute('SELECT * FROM production_orders WHERE id=?',(old['id'],)).fetchone()
            self.assertEqual(r['due_date'],old['due_date']); self.assertTrue(all(r[k] is None for k in RESET_FIELDS))
        self.assertFalse(list(self.c.execute('PRAGMA foreign_key_check')))
    def test_mapping_and_missing(self):
        p=preview_bulk_assembly(self.c,'2003'); mapping={p['unknown'][0]['id']:p['masters'][0]['id']}
        p=preview_bulk_assembly(self.c,'2003',False,mapping)
        old=p['rows'][0]
        self.assertEqual(apply_bulk_assembly(self.c,[p],{'2003':mapping})[:2],(1,1))
        self.assertEqual(dict(self.c.execute('SELECT * FROM production_orders WHERE id=?',(old['id'],)).fetchone()),old)
        self.assertFalse(preview_bulk_assembly(self.c,'2003')['missing'])
    def test_stale(self):
        p=preview_bulk_assembly(self.c,'2001',True)
        with self.c: self.c.execute("UPDATE production_orders SET notes='changed' WHERE id=?",(p['rows'][0]['id'],))
        before=list(self.c.iterdump())
        with self.assertRaises(AssemblyExpansionError): apply_bulk_assembly(self.c,[p])
        self.assertEqual(before,list(self.c.iterdump()))
