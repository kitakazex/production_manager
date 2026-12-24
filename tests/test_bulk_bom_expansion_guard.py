import sqlite3
import unittest
from test_db_fixture import make_test_db
from bom_import import upsert_bom_rows
from procurement_expansion import preview_expansion, apply_expansion, ExpansionError


class BulkBomExpansionGuardTests(unittest.TestCase):
    def setUp(self):
        self.c = make_test_db(row_factory=sqlite3.Row)
        self.addCleanup(self.c.close)
        self.c.executescript('''
        CREATE TABLE import_history(imported_at TEXT,source_file TEXT,row_count INTEGER,notes TEXT);
        CREATE TABLE bulk_procurement_orders(id INTEGER PRIMARY KEY,order_no TEXT);
        CREATE TABLE bulk_procurement_demands(bulk_order_id INTEGER,part_id INTEGER UNIQUE);
        INSERT INTO bulk_procurement_orders VALUES(1,'BULK-000001');
        INSERT INTO bulk_procurement_demands VALUES(1,1);
        ''')

    def import_rows(self, *rows):
        return upsert_bom_rows(self.c, rows, 'test.csv', lambda x: x, lambda x: x or None, ('未手配','発注済'))

    def row(self, **kw):
        return dict(dict(production_no='2001', assembly_process='ID-001', part_no='TEST-PART', quantity=99, status='発注済'), **kw)

    def snapshot(self):
        return [list(map(tuple,self.c.execute('SELECT * FROM '+t+' ORDER BY id' if t!='bulk_procurement_demands' else 'SELECT * FROM '+t))) for t in ('parts','procurements','bulk_procurement_demands')]

    def test_linked_existing_unchanged(self):
        before=self.snapshot(); count, errors=self.import_rows(self.row()); self.assertEqual(count,0); self.assertIn('BULK-000001',errors[0]); self.assertEqual(before,self.snapshot())

    def test_linked_move_unchanged(self):
        before=self.snapshot(); count,errors=self.import_rows(self.row(assembly_process='ID-002')); self.assertEqual(count,0); self.assertIn('移動',errors[0]); self.assertEqual(before,self.snapshot())

    def test_normal_row_in_mixed_batch(self):
        count,errors=self.import_rows(self.row(),self.row(part_no='NEW',quantity=3)); self.assertEqual((count,len(errors)),(1,1)); self.assertEqual(self.c.execute("SELECT quantity FROM parts WHERE part_no='NEW'").fetchone()[0],3); self.assertEqual(self.c.execute('SELECT quantity FROM parts WHERE id=1').fetchone()[0],2)

    def test_after_release(self):
        with self.c: self.c.execute('DELETE FROM bulk_procurement_demands');
        self.assertEqual(self.import_rows(self.row()),(1,[])); self.assertEqual(self.c.execute('SELECT quantity FROM parts WHERE id=1').fetchone()[0],99)

    def test_atomic_on_db_error(self):
        self.c.executescript("CREATE TRIGGER bad BEFORE INSERT ON parts WHEN NEW.part_no='FAIL' BEGIN SELECT RAISE(ABORT,'test'); END;")
        before=self.snapshot()
        with self.assertRaises(sqlite3.Error): self.import_rows(self.row(part_no='NEW'),self.row(part_no='FAIL'))
        self.assertEqual(before,self.snapshot())

    def test_force_blocked_normal_planning_allowed(self):
        self.c.execute("INSERT INTO route_master_steps(route_master_id,process_order,processing_details,created_at,updated_at) VALUES(1,20,'new','x','x')"); self.c.commit()
        force=preview_expansion(self.c,None,force=True,part_id=1)[0]; self.assertIsNone(force['action']); self.assertIn('BULK-000001',force['reason'])
        normal=preview_expansion(self.c,None,part_id=1)[0]; self.assertEqual(normal['action'],'add'); apply_expansion(self.c,[normal]); self.assertEqual(self.c.execute('SELECT count(*) FROM procurements WHERE part_id=1').fetchone()[0],2)

    def test_force_rechecks_new_link(self):
        with self.c: self.c.execute('DELETE FROM bulk_procurement_demands')
        expected=preview_expansion(self.c,None,force=True,part_id=1)[0]; self.assertEqual(expected['action'],'force')
        with self.c: self.c.execute('INSERT INTO bulk_procurement_demands VALUES(1,1)')
        before=self.snapshot()
        with self.assertRaises(ExpansionError): apply_expansion(self.c,[expected])
        self.assertEqual(before,self.snapshot())

    def test_item_master_completes_new_bom_row_only(self):
        from item_master import save_item
        self.c.commit()
        save_item(self.c,'NEW','標準品名','SS400')
        self.assertEqual(self.import_rows(self.row(part_no='NEW',quantity=3)),(1,[]))
        self.assertEqual(tuple(self.c.execute("SELECT part_name,material FROM parts WHERE part_no='NEW'").fetchone()),('標準品名','SS400'))
