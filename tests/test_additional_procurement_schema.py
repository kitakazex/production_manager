import ast
from pathlib import Path
import sqlite3
import unittest
from additional_procurement_schema import ensure_additional_procurement_schema as migrate

SOURCE = Path(__file__).resolve().parents[1]

def baseline_ddl():
    tree = ast.parse((SOURCE / 'main.py').read_text(encoding='utf-8-sig'))
    method = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == '_create_phase1_tables')
    return next(n.value for n in ast.walk(method) if isinstance(n, ast.Constant) and isinstance(n.value,str) and 'CREATE TABLE IF NOT EXISTS procurements' in n.value)

class Proof(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(':memory:'); self.addCleanup(self.c.close)
        c=self.c; c.execute('PRAGMA foreign_keys=ON'); c.executescript(baseline_ddl())
        for col in ('planned_start_date','requested_due_date','response_due_date'):
            c.execute(f'ALTER TABLE procurements ADD COLUMN {col} TEXT')
        c.executescript("""INSERT INTO production_orders(id,series,production_no,created_at,updated_at) VALUES(1,'demo','2001','t','t');
        INSERT INTO parts(id,production_order_id,part_no,quantity,created_at,updated_at) VALUES(101,1,'A',10,'t','t');
        INSERT INTO procurements(id,part_id,process_order,vendor,status,created_at,updated_at,planned_start_date,requested_due_date,response_due_date) VALUES(12,101,10,'A社','発注済','t','t','2026-12-01','2026-12-03','2026-12-04');
        INSERT INTO procurements(id,part_id,process_order,created_at,updated_at) VALUES(99,101,20,'t','t'); DELETE FROM procurements WHERE id=99;
        CREATE TABLE test_link(id INTEGER PRIMARY KEY, procurement_id INTEGER REFERENCES procurements(id) ON DELETE CASCADE); INSERT INTO test_link VALUES(1,12);""")
        self.cols=','.join(r[1] for r in c.execute('PRAGMA table_info(procurements)'))
        self.old=c.execute(f'SELECT {self.cols} FROM procurements').fetchall()
    def add(self,route=1,step=10,reason='部品紛失',proposer='鏃',approver='栞'):
        return self.c.execute("INSERT INTO procurements(part_id,process_order,created_at,updated_at,is_additional,route_id,additional_quantity,reason,proposer,approver) VALUES(101,?,'t','t',1,?,3,?,?,?)",(step,route,reason,proposer,approver))
    def test_preserve(self):
        migrate(self.c); self.assertEqual(self.old,self.c.execute(f'SELECT {self.cols} FROM procurements').fetchall()); self.assertEqual(self.c.execute('SELECT * FROM test_link').fetchall(),[(1,12)]); self.assertEqual(self.c.execute('PRAGMA foreign_key_check').fetchall(),[])
        self.assertEqual(self.c.execute('PRAGMA foreign_keys').fetchone()[0],1)
    def test_sequence(self):
        migrate(self.c); self.assertEqual(self.add().lastrowid,100)
    def test_repeat(self):
        self.assertTrue(migrate(self.c)); self.assertFalse(migrate(self.c))
    def test_rollback(self):
        self.c.execute('CREATE INDEX idx_normal_procurement ON parts(part_no)')
        with self.assertRaises(sqlite3.OperationalError): migrate(self.c)
        self.c.execute('DROP INDEX idx_normal_procurement')
        self.assertEqual(self.old,self.c.execute('SELECT * FROM procurements').fetchall()); self.assertEqual(self.c.execute('SELECT * FROM test_link').fetchall(),[(1,12)]); self.assertEqual(self.c.execute('PRAGMA foreign_keys').fetchone()[0],1); self.assertTrue(migrate(self.c))
    def test_duplicate(self):
        migrate(self.c)
        with self.assertRaises(sqlite3.IntegrityError): self.c.execute("INSERT INTO procurements(part_id,process_order,created_at,updated_at) VALUES(101,10,'t','t')")
        self.add(); self.add(route=2)
        with self.assertRaises(sqlite3.IntegrityError): self.add()
        self.assertEqual(self.c.execute('SELECT count(*) FROM procurements WHERE part_id=101 AND process_order=10').fetchone()[0],3)
    def test_fields(self):
        migrate(self.c)
        for args in ({'reason':''},{'proposer':'　'},{'approver':None}):
            with self.assertRaises(sqlite3.IntegrityError): self.add(**args)
    def test_update_only_selected(self):
        migrate(self.c); i=self.add().lastrowid; self.c.execute("UPDATE procurements SET vendor='B社' WHERE id=?",(i,)); self.assertEqual(self.c.execute('SELECT vendor FROM procurements WHERE id=12').fetchone()[0],'A社')
    def test_upsert(self):
        migrate(self.c); self.add()
        sql="INSERT INTO procurements(part_id,process_order,created_at,updated_at,vendor) VALUES(101,10,'t','t','C社') ON CONFLICT(part_id,process_order)"
        with self.assertRaises(sqlite3.OperationalError): self.c.execute(sql+' DO UPDATE SET vendor=excluded.vendor')
        self.c.execute(sql+' WHERE is_additional=0 DO UPDATE SET vendor=excluded.vendor'); self.assertEqual(self.c.execute('SELECT vendor FROM procurements ORDER BY id').fetchall(),[('C社',),('',)])
    def test_indexes(self):
        migrate(self.c); names={r[1] for r in self.c.execute('PRAGMA index_list(procurements)')}; self.assertTrue({'idx_procurements_part_order','idx_procurements_due','idx_normal_procurement','idx_additional_route_step'} <= names)
    def test_parent_quantity(self):
        migrate(self.c); self.add(); self.assertEqual(self.c.execute('SELECT quantity FROM parts').fetchone()[0],10)



def database_class():
    """Run actual DB methods without importing Qt or opening the application DB."""
    tree = ast.parse((SOURCE / 'main.py').read_text(encoding='utf-8-sig'))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'Database')
    names = {'sqlite3', 'json', 'datetime', 'ensure_assembly_master_tables',
             'ensure_calendar_tables', 'ensure_candidate_settings', 'ensure_bulk_orders',
             'ensure_assembly_plan_links', 'create_tables', 'create_work_order_tables',
             'create_work_order_operation_tables', 'ensure_plan_columns',
             'create_work_order_quantity_tables', 'create_work_order_handoff_tables',
             'create_work_order_delivery_tables', 'ensure_procurement_plan_column'}
    imports = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))
               and any((a.asname or a.name) in names for a in n.names)]
    future = ast.parse('from __future__ import annotations').body
    ns = {}
    exec(compile(ast.Module(body=future + imports + [cls], type_ignores=[]), 'main.py', 'exec'), ns)
    return ns['Database']


class StartupTests(unittest.TestCase):
    def setUp(self):
        cls = database_class()
        self.db = cls.__new__(cls)
        self.c = self.db.conn = sqlite3.connect(':memory:')
        self.c.row_factory = sqlite3.Row
        self.addCleanup(self.c.close)

    def test_new_and_repeated_startup(self):
        self.db.create_schema()
        self.db.seed_sample_data()
        before = self.c.execute('SELECT * FROM production_orders ORDER BY id').fetchall()
        self.db.create_schema()
        self.assertEqual(before, self.c.execute('SELECT * FROM production_orders ORDER BY id').fetchall())
        self.assertEqual(self.c.execute('PRAGMA foreign_key_check').fetchall(), [])
        self.assertIn('is_additional', {r[1] for r in self.c.execute('PRAGMA table_info(procurements)')})

    def test_old_data_and_archive(self):
        self.db._create_phase1_tables()
        self.c.executescript("""INSERT INTO production_orders(id,series,production_no,created_at,updated_at) VALUES(1,'demo','2001','t','t');
        INSERT INTO parts(id,production_order_id,part_no,quantity,created_at,updated_at) VALUES(101,1,'A',10,'t','t');
        INSERT INTO procurements(id,part_id,process_order,vendor,status,created_at,updated_at) VALUES(12,101,10,'A社','発注済','t','t');""")
        old = self.db.snapshot_scope('procurements')
        self.db.create_schema()
        self.assertEqual(self.c.execute('SELECT id,vendor,status,is_additional FROM procurements').fetchone()[:], (12,'A社','発注済',0))
        self.c.execute("INSERT INTO archive_batches(scope,label,archived_at,record_count,payload_json) VALUES('procurements','old','t',1,?)", (__import__('json').dumps(old),))
        self.c.commit()
        self.db.restore_archive(1)
        self.assertEqual(self.c.execute('SELECT id,vendor,status,is_additional FROM procurements').fetchone()[:], (12,'A社','発注済',0))
        self.assertEqual(self.c.execute('PRAGMA foreign_key_check').fetchall(), [])
