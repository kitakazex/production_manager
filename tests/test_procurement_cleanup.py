import sqlite3
import unittest
from procurement_cleanup import clear_all_procurement, guard_step_removal, TABLES
from procurement_conflicts import ProcurementConflict
from test_db_fixture import make_test_db
from additional_procurement import register_additional_procurement

class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.c = make_test_db(row_factory=sqlite3.Row)
        self.addCleanup(self.c.close)
    def test_additional_step_guard(self):
        r=register_additional_procurement(self.c, part_id=1,quantity=3,reason='部品紛失',proposer='A',approver='B',source_step_ids=[1])
        row=self.c.execute('SELECT * FROM procurements WHERE route_id=?',(r,)).fetchone()
        with self.assertRaises(ProcurementConflict): guard_step_removal(self.c,row)
        self.c.execute("INSERT INTO procurements(part_id,process_order,created_at,updated_at,is_additional,route_id,additional_quantity,reason,proposer,approver) VALUES(1,20,'t','t',1,?,3,'部品紛失','A','B')",(r,)); self.c.commit()
        guard_step_removal(self.c,row)
    def test_clear_preserves_parts(self):
        before=self.c.execute('SELECT COUNT(*) FROM parts').fetchone()[0]
        from bulk_procurement_orders import ensure_bulk_orders
        ensure_bulk_orders(self.c)
        self.c.executescript("""INSERT INTO bulk_procurement_orders(id,order_no,part_no,quantity,earliest_start,planned_start,planned_due,duration,minimum_quantity,route_json) VALUES(1,'B-1','A',10,'2026-12-01','2026-12-01','2026-12-03',2,1,'[]');
        INSERT INTO bulk_procurement_demands VALUES(1,1,'P-1','No.1',10,'2026-12-03');
        INSERT INTO bulk_procurement_additions(bulk_order_id,quantity,reason,proposer,approver,route_json) VALUES(1,2,'不足','A','B','[]');
        INSERT INTO bulk_procurement_edits(bulk_order_id,reason,before_json,after_json) VALUES(1,'訂正','{}','{}');
        INSERT INTO bulk_procurement_cancellations(bulk_order_id,reason,snapshot_json) VALUES(1,'取消','{}');
        CREATE TABLE IF NOT EXISTS mes_work_order_sources(id INTEGER);""")
        self.assertGreaterEqual(clear_all_procurement(self.c),6)
        for table,_ in TABLES: self.assertEqual(self.c.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0],0)
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM parts').fetchone()[0],before)
    def test_linked_clear_blocked(self):
        from work_order_sources import SourceError
        self.c.execute('CREATE TABLE IF NOT EXISTS mes_work_order_sources(id INTEGER)'); self.c.execute('INSERT INTO mes_work_order_sources(id) VALUES(1)'); self.c.commit()
        before=self.c.execute('SELECT COUNT(*) FROM procurements').fetchone()[0]
        with self.assertRaises(SourceError): clear_all_procurement(self.c)
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM procurements').fetchone()[0],before)

class AdminAdditionalRemovalTests(unittest.TestCase):
    def setUp(self):
        from admin_mode import AdminMode
        self.c=make_test_db(row_factory=sqlite3.Row); self.addCleanup(self.c.close)
        self.mode=AdminMode(); self.mode.set_enabled(True,confirmed=True)
        self.route=register_additional_procurement(self.c,part_id=1,quantity=3,reason='部品紛失',proposer='A',approver='B',source_step_ids=[1])
        self.other=register_additional_procurement(self.c,part_id=1,quantity=5,reason='部品紛失',proposer='A',approver='B',source_step_ids=[1])
        with self.c:
            self.c.execute("INSERT INTO procurements(part_id,process_order,created_at,updated_at,is_additional,route_id,additional_quantity,reason,proposer,approver,status) VALUES(1,20,'t','t',1,?,3,'部品紛失','A','B','発注済')",(self.route,))
        self.pid=self.c.execute('SELECT id FROM procurements WHERE route_id=? ORDER BY process_order DESC',(self.route,)).fetchone()[0]
    def preview(self, whole=True):
        from procurement_cleanup import additional_removal_preview
        return additional_removal_preview(self.c,self.pid,whole_route=whole)
    def remove(self, preview, confirmed=True):
        from procurement_cleanup import admin_remove_additional
        return admin_remove_additional(self.c,preview,mode=self.mode,confirmed=confirmed)
    def test_whole_route_preserves_other_routes(self):
        before=[tuple(r) for r in self.c.execute('SELECT * FROM procurements WHERE route_id<>? ORDER BY id',(self.route,))]
        self.assertEqual(self.remove(self.preview()),2)
        self.assertEqual([tuple(r) for r in self.c.execute('SELECT * FROM procurements ORDER BY id')],before)
    def test_single_then_last(self):
        self.assertEqual(self.remove(self.preview(False)),1)
        self.pid=self.c.execute('SELECT id FROM procurements WHERE route_id=?',(self.route,)).fetchone()[0]
        self.assertTrue(self.preview(False)['whole_route'])
        self.assertEqual(self.remove(self.preview(False)),1)
    def test_requires_mode_and_confirmation(self):
        p=self.preview()
        with self.assertRaises(ProcurementConflict): self.remove(p,False)
        self.mode.set_enabled(False)
        with self.assertRaises(ProcurementConflict): self.remove(p)
        self.assertEqual(len(self.preview()['rows']),2)
    def test_stale_preview(self):
        p=self.preview()
        with self.c: self.c.execute('UPDATE procurements SET notes=? WHERE id=?',('changed',self.pid))
        with self.assertRaises(ProcurementConflict): self.remove(p)
        self.assertEqual(len(self.preview()['rows']),2)
    def test_linked_operation_blocks(self):
        p=self.preview()
        with self.c:
            self.c.execute('CREATE TABLE mes_work_order_operation_sources(procurement_id INTEGER)')
            self.c.execute('INSERT INTO mes_work_order_operation_sources VALUES (?)',(self.pid,))
        with self.assertRaises(ProcurementConflict): self.remove(p)
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM procurements WHERE route_id=?',(self.route,)).fetchone()[0],2)
    def test_linked_source_blocks(self):
        with self.c:
            self.c.execute('CREATE TABLE mes_work_order_sources(part_id INTEGER,route_id INTEGER)')
            self.c.execute('INSERT INTO mes_work_order_sources VALUES(1,?)',(self.route,))
        with self.assertRaises(ProcurementConflict): self.preview()
    def test_delete_failure_rolls_back_entire_route(self):
        p=self.preview()
        with self.c:
            self.c.execute(f"CREATE TRIGGER reject_last BEFORE DELETE ON procurements WHEN OLD.id={self.pid} BEGIN SELECT RAISE(ABORT, 'test failure'); END")
        with self.assertRaises(sqlite3.IntegrityError): self.remove(p)
        self.assertEqual(self.preview(),p)
