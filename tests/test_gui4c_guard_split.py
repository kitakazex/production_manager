import sqlite3
import unittest
from admin_mode import AdminMode
from progress_rollback_guard import is_rollback
from progress_tree_start import sync_start, split_label
from work_order_operations import update_order_operation_state, WorkOrderOperationError
from manufacturing_flow import set_step_state, FlowError

class GuardAndSplitTests(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(':memory:'); self.addCleanup(self.c.close)
        self.c.executescript('''
        CREATE TABLE mes_work_order_operations(id,work_order_id,process_order,process_name,owner_kind,owner_name,work_state,completed_on);
        CREATE TABLE mes_work_order_sources(work_order_id,kind,part_id,route_id);
        CREATE TABLE mes_work_order_operation_sources(operation_id,procurement_id,source_process_order);
        CREATE TABLE mes_work_order_quantity_records(operation_id,processed_qty,good_qty,defective_qty,deleted_at);
        CREATE TABLE mes_work_order_handoffs(from_operation_id,to_operation_id,handed_qty,deleted_at);
        INSERT INTO mes_work_order_operations VALUES(21,2,10,'購入','社外','A','未着手',NULL),(11,1,10,'購入','社外','A','未着手',NULL);
        INSERT INTO mes_work_order_sources VALUES(1,'individual',10,0),(2,'individual',10,0);
        INSERT INTO mes_work_order_operation_sources VALUES(21,1,10),(11,1,10);
        CREATE TABLE procurements(id,status);
        INSERT INTO procurements VALUES(1,'未手配');
        CREATE TABLE manufacturing_steps(id,part_id,process_order,process_name,work_state,owner_kind,owner_name,completed_on,progress_percent);
        CREATE TABLE part_flow_milestones(part_id,milestone,completed_on);
        INSERT INTO manufacturing_steps VALUES(1,10,10,'加工','着手中','社内','A',NULL,0);
        ''')
        self.old=dict(id=1,status='未手配',procurement_type='部品購入',part_id=10,route_id=0,process_order=10)
    def apply(self):
        with self.c:
            self.c.execute("UPDATE procurements SET status='発注済'")
            return sync_start(self.c,self.old,dict(self.old,status='発注済'))
    def test_split_first_and_notice(self):
        self.assertIn('残り1件', self.apply())
        self.assertEqual(self.c.execute('SELECT work_state FROM mes_work_order_operations ORDER BY id').fetchall(), [('着手中',),('未着手',)])
        self.assertIn('自動連携',split_label(self.c,11)); self.assertIn('手動',split_label(self.c,21))
    def test_first_started_no_second(self):
        self.apply(); self.apply()
        self.assertEqual(self.c.execute('SELECT work_state FROM mes_work_order_operations WHERE id=21').fetchone()[0],'未着手')
    def test_mes_ordinary_rollback(self):
        self.apply()
        with self.assertRaisesRegex(WorkOrderOperationError,'管理者モード'): update_order_operation_state(self.c,11,'未着手')
    def test_old_ordinary_rollback(self):
        with self.assertRaisesRegex(FlowError,'管理者モード'): set_step_state(self.c,1,'未着手')
    def test_old_admin_rollback(self):
        mode=AdminMode(); mode.set_enabled(True,confirmed=True)
        set_step_state(self.c,1,'未着手',mode=mode)
        self.assertEqual(self.c.execute('SELECT work_state FROM manufacturing_steps').fetchone()[0],'未着手')
    def test_stop_resume(self):
        self.apply(); update_order_operation_state(self.c,11,'トラブル／停止中'); update_order_operation_state(self.c,11,'着手中')
        self.assertFalse(is_rollback('トラブル／停止中','着手中'))
    def test_completed_reopen(self):
        self.assertTrue(is_rollback('完了','着手中'))
        self.assertTrue(is_rollback('完了','トラブル／停止中'))
    def test_linked_admin_rollback_blocked_until_sync(self):
        self.apply()
        mode=AdminMode(); mode.set_enabled(True,confirmed=True)
        with self.assertRaisesRegex(WorkOrderOperationError,'連携訂正'): update_order_operation_state(self.c,11,'未着手',mode=mode)
        self.assertEqual(self.c.execute('SELECT work_state FROM mes_work_order_operations WHERE id=11').fetchone()[0],'着手中')
