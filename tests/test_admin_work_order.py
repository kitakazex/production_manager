import unittest
import test_work_order_management as fixture
from admin_mode import AdminMode
from admin_work_order import deletion_snapshot, admin_delete_order
from work_order_issue import issued_quantity
from work_order_management import delete_order, order_snapshot

class AdminDeletionTests(unittest.TestCase):
    def setUp(self):
        f=fixture.ManagementTests('test_edit_delete'); f.setUp(); self.addCleanup(f.doCleanups)
        self.c=f.c; self.k=f.k; self.oid=f.f.legacy_issue(self.k,'target',2); self.other=f.f.legacy_issue(self.k,'other',1)
        self.mode=AdminMode(); self.mode.set_enabled(True,confirmed=True)
        self.op=self.c.execute('SELECT id FROM mes_work_order_operations WHERE work_order_id=? ORDER BY process_order',(self.oid,)).fetchone()[0]
        with self.c:
            self.c.execute("UPDATE mes_work_order_operations SET work_state='着手中' WHERE id=?",(self.op,))
            self.c.execute("INSERT INTO mes_work_order_quantity_records(operation_id,recorded_on,processed_qty,good_qty,defective_qty,created_at,deleted_at) VALUES (?,'2026-12-09',1,1,0,'now','now')",(self.op,))
    def test_admin_deletes_and_restores_capacity(self):
        with self.assertRaises(ValueError): delete_order(self.c,self.oid,order_snapshot(self.c,self.oid))
        admin_delete_order(self.c,self.oid,deletion_snapshot(self.c,self.oid),mode=self.mode,confirmed=True)
        self.assertEqual(issued_quantity(self.c,self.k),1)
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM mes_work_order_quantity_records').fetchone()[0],0)
        self.assertTrue(self.c.execute('SELECT 1 FROM mes_work_orders WHERE id=?',(self.other,)).fetchone())
        self.assertEqual(self.c.execute('PRAGMA foreign_key_check').fetchall(),[])
    def test_requires_mode_and_confirmation(self):
        snap=deletion_snapshot(self.c,self.oid)
        with self.assertRaises(ValueError): admin_delete_order(self.c,self.oid,snap,mode=self.mode)
        self.mode.set_enabled(False)
        with self.assertRaises(ValueError): admin_delete_order(self.c,self.oid,snap,mode=self.mode,confirmed=True)
        self.assertEqual(issued_quantity(self.c,self.k),3)
    def test_stale_snapshot(self):
        snap=deletion_snapshot(self.c,self.oid)
        with self.c: self.c.execute("UPDATE mes_work_order_quantity_records SET created_at='later'")
        with self.assertRaises(ValueError): admin_delete_order(self.c,self.oid,snap,mode=self.mode,confirmed=True)
        self.assertEqual(issued_quantity(self.c,self.k),3)
    def test_rollback(self):
        with self.c: self.c.execute("CREATE TRIGGER deny_delete BEFORE DELETE ON mes_work_orders BEGIN SELECT RAISE(ABORT,'test'); END")
        snap=deletion_snapshot(self.c,self.oid)
        import sqlite3
        with self.assertRaises(sqlite3.Error): admin_delete_order(self.c,self.oid,snap,mode=self.mode,confirmed=True)
        self.assertEqual(deletion_snapshot(self.c,self.oid),snap)
    def test_history_and_active_records_removed(self):
        with self.c:
            rid=self.c.execute("SELECT id FROM mes_work_order_quantity_records WHERE operation_id=?",(self.op,)).fetchone()[0]
            self.c.execute("INSERT INTO mes_work_order_quantity_delete_history(quantity_record_id,operation_id,old_recorded_on,old_processed_qty,old_good_qty,old_defective_qty,deleted_at) VALUES (?,?,'2026-12-09',1,1,0,'now')",(rid,self.op))
            self.c.execute("INSERT INTO mes_work_order_deliveries(work_order_id,delivered_on,delivered_qty,created_at) VALUES (?,'2026-12-09',1,'now')",(self.oid,))
        admin_delete_order(self.c,self.oid,deletion_snapshot(self.c,self.oid),mode=self.mode,confirmed=True)
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM mes_work_order_quantity_delete_history').fetchone()[0],0)
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM mes_work_order_deliveries').fetchone()[0],0)
