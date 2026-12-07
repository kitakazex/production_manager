import sqlite3
import unittest
from procurement_expansion import preview_expansion, apply_expansion

class AllExpansionTests(unittest.TestCase):
    def test_all_and_preserve_vendor(self):
        c=sqlite3.connect(':memory:'); self.addCleanup(c.close)
        c.executescript('''
        CREATE TABLE production_orders(id INTEGER PRIMARY KEY, production_no TEXT, assembly_process TEXT);
        CREATE TABLE parts(id INTEGER PRIMARY KEY, production_order_id INTEGER, part_no TEXT, part_name TEXT);
        CREATE TABLE route_masters(id INTEGER PRIMARY KEY, part_no TEXT, route_name TEXT);
        CREATE TABLE route_master_steps(id INTEGER PRIMARY KEY,route_master_id INTEGER,process_order INTEGER,procurement_type TEXT,processing_details TEXT,vendor TEXT,notes TEXT);
        CREATE TABLE procurements(id INTEGER PRIMARY KEY,part_id INTEGER,process_order INTEGER,procurement_type TEXT,processing_details TEXT,vendor TEXT,status TEXT,notes TEXT,created_at TEXT,updated_at TEXT);
        INSERT INTO production_orders VALUES(1,'A','X'),(2,'B','X');
        INSERT INTO parts VALUES(1,1,'P','part'),(2,2,'P','part');
        INSERT INTO route_masters VALUES(1,'P','standard');
        INSERT INTO route_master_steps VALUES(1,1,10,'加工','cut','A','');
        INSERT INTO procurements(part_id,process_order,procurement_type,processing_details,vendor,status) VALUES(1,10,'加工','cut','B','未手配');
        ''')
        rows=preview_expansion(c,None); self.assertEqual([r['production_no'] for r in rows],['A','B']); self.assertEqual(rows[0]['status'],'展開済み'); self.assertEqual(apply_expansion(c,[rows[1]]),(1,1,0)); self.assertEqual(c.execute('SELECT vendor FROM procurements ORDER BY part_id').fetchall(),[('B',),('A',)])
        self.assertEqual(len(preview_expansion(c,'A')),1)

class MissingExpansionTests(unittest.TestCase):
    def setUp(self):
        self.c = c = sqlite3.connect(':memory:'); self.addCleanup(c.close)
        c.executescript('''
        CREATE TABLE production_orders(id INTEGER PRIMARY KEY, production_no TEXT, assembly_process TEXT);
        CREATE TABLE parts(id INTEGER PRIMARY KEY, production_order_id INTEGER, part_no TEXT, part_name TEXT);
        CREATE TABLE route_masters(id INTEGER PRIMARY KEY, part_no TEXT, route_name TEXT);
        CREATE TABLE route_master_steps(id INTEGER PRIMARY KEY,route_master_id INTEGER,process_order INTEGER,procurement_type TEXT,processing_details TEXT,vendor TEXT,notes TEXT);
        CREATE TABLE procurements(id INTEGER PRIMARY KEY,part_id INTEGER,process_order INTEGER,procurement_type TEXT,processing_details TEXT,vendor TEXT,status TEXT,notes TEXT,created_at TEXT,updated_at TEXT,due_date TEXT,issue_date TEXT,actual_received_date TEXT,UNIQUE(part_id,process_order));
        INSERT INTO production_orders VALUES(1,'A','X');
        INSERT INTO parts VALUES(1,1,'P','part'),(2,1,'P','part');
        INSERT INTO route_masters VALUES(1,'P','standard');
        INSERT INTO route_master_steps VALUES(1,1,10,'加工','cut','A',''),(2,1,20,'加工','drill','A',''),(3,1,30,'加工','inspect','A','');
        INSERT INTO procurements VALUES(1,1,10,'加工','cut','B','未手配','keep','old','old','2026-12-01',NULL,NULL),(2,1,40,'加工','extra','B','未手配','keep','old','old',NULL,NULL,NULL);
        ''')
    def test_missing_preserves_rows_and_repeated_execution(self):
        c=self.c; before=c.execute('SELECT * FROM procurements ORDER BY id').fetchall()
        rows=preview_expansion(c,None); self.assertEqual(rows[0]['status'],'不足工程あり'); self.assertEqual([s['process_order'] for s in rows[0]['steps']],[20,30]); self.assertEqual(apply_expansion(c,rows),(2,5,0)); self.assertEqual(c.execute('SELECT * FROM procurements WHERE id IN (1,2) ORDER BY id').fetchall(),before); self.assertTrue(all(not r['action'] for r in preview_expansion(c,None)))
    def test_conflict(self):
        self.c.execute("UPDATE procurements SET processing_details='changed' WHERE id=1"); self.c.commit(); r=preview_expansion(self.c,None)[0]; self.assertEqual(r['status'],'工程競合'); self.assertIsNone(r['action'])
    def test_progress(self):
        self.c.execute("UPDATE procurements SET issue_date='2026-12-01' WHERE id=1"); self.c.commit(); self.assertIsNone(preview_expansion(self.c,None)[0]['action'])
    def test_stale_rolls_back(self):
        from procurement_expansion import ExpansionError
        rows=preview_expansion(self.c,None); self.c.execute("UPDATE parts SET part_name='changed' WHERE id=2"); self.c.commit(); before=self.c.execute('SELECT * FROM procurements').fetchall()
        with self.assertRaises(ExpansionError): apply_expansion(self.c,rows)
        self.assertEqual(self.c.execute('SELECT * FROM procurements').fetchall(),before)
    def test_force_replaces_only_selected(self):
        c=self.c
        c.execute("UPDATE procurements SET processing_details='changed' WHERE id=1"); c.commit()
        self.assertIsNone(preview_expansion(c,None)[0]['action'])
        rows=preview_expansion(c,None,force=True)
        self.assertEqual(rows[0]['action'],'force')
        self.assertEqual(apply_expansion(c,[rows[0]]),(1,3,1))
        self.assertEqual(c.execute('SELECT process_order,vendor,due_date FROM procurements ORDER BY process_order').fetchall(),[(10,'A',None),(20,'A',None),(30,'A',None)])
    def test_force_warns_mes(self):
        c=self.c; c.executescript("CREATE TABLE mes_work_orders(part_no TEXT); INSERT INTO mes_work_orders VALUES('P');")
        r=preview_expansion(c,None,force=True)[0]; self.assertEqual(r['action'],'force'); self.assertIn('MES製作指示',r['reason']); apply_expansion(c,[r]); self.assertEqual(c.execute('SELECT * FROM mes_work_orders').fetchall(),[('P',)])
    def test_force_warns_response(self):
        c=self.c; c.execute('ALTER TABLE procurements ADD COLUMN response_due_date TEXT'); c.execute("UPDATE procurements SET response_due_date='2026-12-01',status='発注済',issue_date='2026-11-30' WHERE id=1"); c.commit()
        r=preview_expansion(c,None,force=True)[0]; self.assertEqual(r['action'],'force'); self.assertIn('回答納期',r['reason']); apply_expansion(c,[r]); self.assertEqual(c.execute('SELECT DISTINCT status FROM procurements').fetchall(),[('未手配',)])
    def test_single_scope_and_master_selection(self):
        c=self.c; c.execute("INSERT INTO route_masters VALUES(2,'P','other')"); c.execute("INSERT INTO route_master_steps VALUES(4,2,50,'加工','other','C','')"); c.commit()
        self.assertIsNone(preview_expansion(c,None,force=True,part_id=1)[0]['action'])
        rows=preview_expansion(c,'A','X',force=True,part_id=1,master_id=2); self.assertEqual(len(rows),1); apply_expansion(c,rows); self.assertEqual(c.execute('SELECT process_order FROM procurements WHERE part_id=1').fetchall(),[(50,)])
    def test_force_related_change_rejected(self):
        from procurement_expansion import ExpansionError
        c=self.c; c.executescript('CREATE TABLE mes_work_orders(part_no TEXT);'); r=preview_expansion(c,None,force=True)[0]; c.execute("INSERT INTO mes_work_orders VALUES('P')"); c.commit()
        with self.assertRaises(ExpansionError): apply_expansion(c,[r])
    def test_force_preserves_fk_reference(self):
        from procurement_expansion import ExpansionError
        c=self.c; c.executescript('PRAGMA foreign_keys=ON; CREATE TABLE linked(id INTEGER REFERENCES procurements(id) ON DELETE CASCADE); INSERT INTO linked VALUES(1);'); r=preview_expansion(c,None,force=True)[0]
        with self.assertRaises(ExpansionError): apply_expansion(c,[r])
        self.assertEqual(c.execute('SELECT * FROM linked').fetchall(),[(1,)])
    def test_force_rechecks_protection(self):
        from procurement_expansion import ExpansionError
        c=self.c; rows=preview_expansion(c,None,force=True); c.execute("UPDATE procurements SET issue_date='2026-12-01' WHERE id=1"); c.commit()
        before=c.execute('SELECT * FROM procurements').fetchall()
        with self.assertRaises(ExpansionError): apply_expansion(c,[rows[1],rows[0]])
        self.assertEqual(c.execute('SELECT * FROM procurements').fetchall(),before)
