import sqlite3
import unittest
from work_order_operations import update_order_operation_state, WorkOrderOperationError
from progress_reverse_start import display_status

class ReverseStartTests(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(':memory:'); self.addCleanup(self.c.close)
        self.c.executescript('''
        CREATE TABLE procurements(id,part_id,route_id,process_order,procurement_type,status,is_additional,updated_at);
        CREATE TABLE mes_work_order_operations(id,work_order_id,process_order,process_name,owner_kind,owner_name,work_state,completed_on);
        CREATE TABLE mes_work_order_sources(work_order_id,kind,part_id,route_id);
        CREATE TABLE mes_work_order_operation_sources(operation_id,procurement_id,source_process_order);
        CREATE TABLE mes_work_order_quantity_records(operation_id,processed_qty,good_qty,defective_qty,deleted_at);
        CREATE TABLE mes_work_order_handoffs(from_operation_id,to_operation_id,handed_qty,deleted_at);
        INSERT INTO procurements VALUES(1,10,0,10,'社内製作','未手配',0,'old'),(2,20,0,10,'部品購入','未手配',0,'old'),(3,30,0,10,'社外製作','未手配',0,'old'),(4,10,5,10,'社内製作','未手配',1,'old');
        INSERT INTO mes_work_order_operations VALUES(11,1,10,'加工','社内','A','未着手',NULL),(21,2,10,'購入','社外','A','未着手',NULL),(31,3,10,'外注','社外','A','未着手',NULL),(41,4,10,'追加','社内','A','未着手',NULL),(51,5,10,'独立','社内','A','未着手',NULL),(61,6,10,'分割','社内','A','未着手',NULL);
        INSERT INTO mes_work_order_sources VALUES(1,'individual',10,0),(2,'individual',20,0),(3,'individual',30,0),(4,'individual_additional',10,5),(6,'individual',10,0);
        INSERT INTO mes_work_order_operation_sources VALUES(11,1,10),(21,2,10),(31,3,10),(41,4,10),(61,1,10);
        ''')
    def start(self, oid):
        update_order_operation_state(self.c,oid,'着手中',sync_procurement=True)
    def statuses(self):
        return [r[0] for r in self.c.execute('SELECT status FROM procurements ORDER BY id')]
    def test_internal_and_display(self):
        self.start(11)
        self.assertEqual(self.statuses(),['発注済','未手配','未手配','未手配'])
        self.assertEqual(display_status('社内製作','発注済'),'手配済')
    def test_external_and_purchase(self):
        self.start(21); self.start(31)
        self.assertEqual(self.statuses(),['未手配','発注済','発注済','未手配'])
        for kind in ('部品購入','社外製作'): self.assertEqual(display_status(kind,'発注済'),'発注済')
    def test_additional_independent(self):
        self.start(41); self.assertEqual(self.statuses(),['未手配','未手配','未手配','発注済'])
    def test_bad_link_atomic(self):
        with self.c: self.c.execute('UPDATE mes_work_order_sources SET part_id=20 WHERE work_order_id=1')
        with self.assertRaises(WorkOrderOperationError): self.start(11)
        self.assertEqual(self.statuses(),['未手配']*4)
        self.assertEqual(self.c.execute('SELECT work_state FROM mes_work_order_operations WHERE id=11').fetchone()[0],'未着手')
    def test_advanced_preserved(self):
        with self.c: self.c.execute("UPDATE procurements SET status='納入済' WHERE id=1")
        self.start(11); self.assertEqual(self.statuses()[0],'納入済')
    def test_independent_and_legacy_split(self):
        self.start(51); self.assertEqual(self.statuses(),['未手配']*4)
        self.start(61); self.assertEqual(self.statuses()[0],'発注済')
        self.assertEqual(self.c.execute('SELECT work_state FROM mes_work_order_operations WHERE id=11').fetchone()[0],'未着手')
    def test_ordinary_rollback_still_blocked(self):
        self.start(11)
        with self.assertRaisesRegex(WorkOrderOperationError,'管理者モード'):
            update_order_operation_state(self.c,11,'未着手',sync_procurement=True)
        self.assertEqual(self.statuses()[0],'発注済')
