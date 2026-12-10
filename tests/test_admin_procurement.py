import sqlite3
import unittest
from test_db_fixture import make_test_db
from admin_mode import AdminMode
from admin_procurement import rollback_status
from procurement_conflicts import ProcurementConflict

class AdminProcurementTests(unittest.TestCase):
    def setUp(self):
        self.c=make_test_db(row_factory=sqlite3.Row); self.addCleanup(self.c.close)
        self.mode=AdminMode(); self.mode.set_enabled(True,confirmed=True)
        with self.c:
            self.pid=self.c.execute("INSERT INTO procurements(part_id,process_order,status,issue_date,created_at,updated_at) VALUES(2,990,'発注済','2026-12-09','now','now')").lastrowid
    def snapshot(self): return dict(self.c.execute('SELECT * FROM procurements WHERE id=?',(self.pid,)).fetchone())
    def apply(self,target,expected=None,confirmed=True):
        rollback_status(self.c,self.pid,self.snapshot() if expected is None else expected,target,mode=self.mode,confirmed=confirmed)
    def test_status_only(self):
        old=self.snapshot(); self.apply('未手配'); new=self.snapshot()
        self.assertEqual(new['status'],'未手配'); self.assertEqual(new['issue_date'],old['issue_date'])
        self.assertEqual({k:v for k,v in new.items() if k not in ('status','updated_at')},{k:v for k,v in old.items() if k not in ('status','updated_at')})
    def test_confirmation(self):
        with self.assertRaises(ProcurementConflict): self.apply('未手配',confirmed=False)
        self.mode.set_enabled(False)
        with self.assertRaises(ProcurementConflict): self.apply('未手配')
    def test_forward_rejected(self):
        with self.assertRaises(ProcurementConflict): self.apply('納入済')
    def test_stale(self):
        old=self.snapshot()
        with self.c: self.c.execute('UPDATE procurements SET notes=? WHERE id=?',('changed',self.pid))
        with self.assertRaises(ProcurementConflict): self.apply('未手配',old)
    def test_received_protected(self):
        with self.c: self.c.execute("UPDATE procurements SET status='入庫済',actual_received_date='2026-12-09' WHERE id=?",(self.pid,))
        with self.assertRaises(ProcurementConflict): self.apply('発注済')
        self.apply('納入済')
        self.assertEqual(self.snapshot()['actual_received_date'],'2026-12-09')
    def test_linked_route_protected(self):
        with self.c:
            self.c.execute('CREATE TABLE mes_work_order_operation_sources(procurement_id INTEGER)')
            self.c.execute('INSERT INTO mes_work_order_operation_sources VALUES (?)',(self.pid,))
        with self.assertRaisesRegex(ProcurementConflict,'接続済み'): self.apply('未手配')
        self.assertEqual(self.snapshot()['status'],'発注済')
