import sqlite3
import unittest
from admin_mode import AdminMode
from admin_procurement import rollback_status
from procurement_conflicts import ProcurementConflict
from work_order_operations import update_order_operation_state, WorkOrderOperationError


class LinkedRollbackTests(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(':memory:'); self.addCleanup(self.c.close)
        self.mode = AdminMode(); self.mode.set_enabled(True, confirmed=True)
        self.c.executescript('''
        CREATE TABLE procurements(id,part_id,route_id,process_order,procurement_type,status,is_additional,updated_at,actual_received_date,issue_date);
        CREATE TABLE mes_work_order_operations(id,work_order_id,process_order,process_name,owner_kind,owner_name,work_state,completed_on);
        CREATE TABLE mes_work_order_sources(work_order_id,kind,part_id,route_id);
        CREATE TABLE mes_work_order_operation_sources(operation_id,procurement_id,source_process_order);
        CREATE TABLE mes_work_order_quantity_records(operation_id,processed_qty,good_qty,defective_qty,deleted_at);
        CREATE TABLE mes_work_order_handoffs(from_operation_id,to_operation_id,handed_qty,deleted_at);
        CREATE TABLE mes_work_order_deliveries(work_order_id,delivered_qty,deleted_at);
        INSERT INTO procurements VALUES(1,10,0,10,'社内製作','発注済',0,'old',NULL,'2026-12-11'),(2,10,0,20,'社外製作','未手配',0,'old',NULL,NULL);
        INSERT INTO mes_work_order_operations VALUES(11,1,10,'加工','社内','A','着手中',NULL),(12,1,20,'外注','社外','B','未着手',NULL);
        INSERT INTO mes_work_order_sources VALUES(1,'individual',10,0);
        INSERT INTO mes_work_order_operation_sources VALUES(11,1,10),(12,2,20);
        ''')
    def snapshot(self):
        cur=self.c.execute('SELECT * FROM procurements WHERE id=1')
        return dict(zip((d[0] for d in cur.description),cur.fetchone()))
    def states(self):
        return (self.snapshot()['status'],self.c.execute('SELECT work_state FROM mes_work_order_operations WHERE id=11').fetchone()[0])
    def execution(self):
        update_order_operation_state(self.c,11,'未着手',mode=self.mode,sync_procurement=True)
    def procurement(self):
        rollback_status(self.c,1,self.snapshot(),'未手配',mode=self.mode,confirmed=True)
    def test_execution(self):
        self.execution(); self.assertEqual(self.states(),('未手配','未着手'))
        self.assertEqual(self.snapshot()['issue_date'],'2026-12-11')
    def test_procurement(self):
        self.procurement(); self.assertEqual(self.states(),('未手配','未着手'))
    def test_normal_denied(self):
        self.mode.set_enabled(False)
        with self.assertRaises(WorkOrderOperationError): self.execution()
        with self.assertRaises(ProcurementConflict): self.procurement()
        self.assertEqual(self.states(),('発注済','着手中'))
    def test_quantity_preserved(self):
        with self.c: self.c.execute('INSERT INTO mes_work_order_quantity_records VALUES(11,1,1,0,NULL)')
        with self.assertRaises(WorkOrderOperationError): self.execution()
        with self.assertRaises(ProcurementConflict): self.procurement()
        self.assertEqual(self.states(),('発注済','着手中'))
    def test_split_denied(self):
        with self.c: self.c.execute("INSERT INTO mes_work_order_sources VALUES(2,'individual',10,0)")
        with self.assertRaises(WorkOrderOperationError): self.execution()
        self.assertEqual(self.states(),('発注済','着手中'))
    def test_received_denied(self):
        with self.c: self.c.execute("UPDATE procurements SET actual_received_date='2026-12-12' WHERE id=1")
        with self.assertRaises(WorkOrderOperationError): self.execution()
        self.assertEqual(self.states(),('発注済','着手中'))
    def test_downstream_denied(self):
        with self.c: self.c.execute("UPDATE mes_work_order_operations SET work_state='着手中' WHERE id=12")
        with self.assertRaises(ProcurementConflict): self.procurement()
        self.assertEqual(self.states(),('発注済','着手中'))
    def test_delivery_denied(self):
        with self.c: self.c.execute('INSERT INTO mes_work_order_deliveries VALUES(1,1,NULL)')
        with self.assertRaises(WorkOrderOperationError): self.execution()
        self.assertEqual(self.states(),('発注済','着手中'))
    def test_bad_link(self):
        with self.c: self.c.execute('UPDATE mes_work_order_sources SET part_id=99')
        with self.assertRaises(WorkOrderOperationError): self.execution()
        self.assertEqual(self.states(),('発注済','着手中'))
    def test_atomic_on_write_failure(self):
        self.c.executescript("CREATE TRIGGER fail BEFORE UPDATE ON mes_work_order_operations BEGIN SELECT RAISE(ABORT,'test'); END;")
        with self.assertRaises(sqlite3.IntegrityError): self.execution()
        self.assertEqual(self.states(),('発注済','着手中'))

    def test_completed_without_active_actual_can_rollback(self):
        with self.c: self.c.execute("UPDATE mes_work_order_operations SET work_state='完了',completed_on='2026-12-12' WHERE id=11")
        self.execution(); self.assertEqual(self.states(),('未手配','未着手'))
    def test_completed_with_actual_cannot_rollback(self):
        with self.c:
            self.c.execute("UPDATE mes_work_order_operations SET work_state='完了',completed_on='2026-12-12' WHERE id=11")
            self.c.execute('INSERT INTO mes_work_order_quantity_records VALUES(11,1,1,0,NULL)')
        with self.assertRaises(WorkOrderOperationError): self.execution()
        self.assertEqual(self.states(),('発注済','完了'))

    def test_direct_and_staged_rollback_after_actual_cancellation(self):
        for staged in (False, True):
            with self.subTest(staged=staged):
                with self.c:
                    self.c.execute("UPDATE procurements SET status='発注済' WHERE id IN (1,2)")
                    self.c.execute("UPDATE mes_work_order_operations SET work_state='完了',completed_on='2026-12-12' WHERE id IN (11,12)")
                    self.c.execute('DELETE FROM mes_work_order_handoffs')
                    self.c.execute('INSERT INTO mes_work_order_handoffs VALUES(11,12,5,NULL)')
                    self.c.execute('DELETE FROM mes_work_order_quantity_records')
                    self.c.execute("INSERT INTO mes_work_order_quantity_records VALUES(12,5,5,0,'2026-12-15')")
                if staged:
                    update_order_operation_state(self.c,12,'着手中',mode=self.mode,sync_procurement=True)
                update_order_operation_state(self.c,12,'未着手',mode=self.mode,sync_procurement=True)
                self.assertEqual(self.c.execute('SELECT work_state FROM mes_work_order_operations WHERE id=12').fetchone()[0],'未着手')
                self.assertEqual(self.c.execute('SELECT status FROM procurements WHERE id=2').fetchone()[0],'未手配')
                self.assertEqual(self.c.execute('SELECT handed_qty FROM mes_work_order_handoffs WHERE to_operation_id=12 AND deleted_at IS NULL').fetchone()[0],5)

    def test_outgoing_handoff_still_protected(self):
        with self.c:
            self.c.execute('INSERT INTO mes_work_order_handoffs VALUES(11,12,1,NULL)')
        with self.assertRaises(WorkOrderOperationError): self.execution()
        self.assertEqual(self.states(),('発注済','着手中'))
