import sqlite3
import unittest
from progress_tree_start import sync_start
from procurement_conflicts import ProcurementConflict

class TreeStartTests(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(':memory:'); self.addCleanup(self.c.close)
        self.c.executescript('''
        CREATE TABLE procurements(id,status);
        INSERT INTO procurements VALUES(1,'未手配');
        CREATE TABLE mes_work_orders(id,planned_quantity);
        INSERT INTO mes_work_orders VALUES(1,10),(2,10);
        CREATE TABLE mes_work_order_operations(id,work_order_id,process_order,process_name,owner_kind,owner_name,work_state,completed_on);
        CREATE TABLE mes_work_order_sources(work_order_id,kind,part_id,route_id);
        CREATE TABLE mes_work_order_operation_sources(operation_id,procurement_id,source_process_order);
        CREATE TABLE mes_work_order_quantity_records(operation_id,processed_qty,good_qty,defective_qty,deleted_at);
        CREATE TABLE mes_work_order_handoffs(from_operation_id,to_operation_id,handed_qty,deleted_at);
        INSERT INTO mes_work_order_operations VALUES(11,1,10,'加工','社内','A','未着手',NULL),(12,1,20,'加工','社内','A','未着手',NULL),(21,2,10,'加工','社内','A','未着手',NULL);
        INSERT INTO mes_work_order_sources VALUES(1,'individual',10,0),(2,'individual',20,0);
        INSERT INTO mes_work_order_operation_sources VALUES(11,1,10),(12,2,20),(21,3,10);
        ''')
        self.old=dict(id=1,status='未手配',procurement_type='社内製作',part_id=10,route_id=0,process_order=10)
    def apply(self, **kw):
        with self.c:
            self.c.execute("UPDATE procurements SET status='発注済'")
            sync_start(self.c,self.old,dict(self.old, status='発注済') | kw)
    def states(self):
        return [r[0] for r in self.c.execute('SELECT work_state FROM mes_work_order_operations ORDER BY id')]
    def test_exact_target(self):
        self.apply(); self.assertEqual(self.states(),['着手中','未着手','未着手'])
    def test_preserve_stopped(self):
        with self.c: self.c.execute("UPDATE mes_work_order_operations SET work_state='トラブル／停止中' WHERE id=11")
        self.apply(); self.assertEqual(self.states()[0],'トラブル／停止中')
    def test_mismatch_rollback(self):
        with self.assertRaises(ProcurementConflict): self.apply(part_id=99)
        self.assertEqual(self.c.execute('SELECT status FROM procurements').fetchone()[0],'未手配')
    def test_split_rollback(self):
        with self.c: self.c.execute('UPDATE mes_work_order_operation_sources SET procurement_id=1 WHERE operation_id=21')
        with self.assertRaises(ProcurementConflict): self.apply()
        self.assertEqual(self.states(),['未着手']*3)
    def test_external_owner_mismatch(self):
        with self.assertRaises(ProcurementConflict): self.apply(procurement_type='社外製作')
        self.assertEqual(self.states(),['未着手']*3)
        self.assertEqual(self.c.execute('SELECT status FROM procurements').fetchone()[0],'未手配')
    def test_external_manufacturing(self):
        with self.c: self.c.execute("UPDATE mes_work_order_operations SET owner_kind='社外' WHERE id=11")
        self.apply(procurement_type='社外製作')
        self.assertEqual(self.states(),['着手中','未着手','未着手'])
    def test_purchase(self):
        with self.c: self.c.execute("UPDATE mes_work_order_operations SET owner_kind='社外' WHERE id=11")
        self.apply(procurement_type='部品購入')
        self.assertEqual(self.states(),['着手中','未着手','未着手'])
    def test_unknown_type_preserved(self):
        self.apply(procurement_type='購入品')
        self.assertEqual(self.states(),['未着手']*3)
    def test_purchase_split_rollback(self):
        with self.c:
            self.c.execute("UPDATE mes_work_order_operations SET owner_kind='社外' WHERE id IN (11,21)")
            self.c.execute('UPDATE mes_work_order_operation_sources SET procurement_id=1 WHERE operation_id=21')
        with self.assertRaises(ProcurementConflict): self.apply(procurement_type='部品購入')
        self.assertEqual(self.states(),['未着手']*3)
        self.assertEqual(self.c.execute('SELECT status FROM procurements').fetchone()[0],'未手配')
    def test_predecessor_guard(self):
        with self.c:
            self.c.execute('UPDATE mes_work_order_operation_sources SET procurement_id=99 WHERE operation_id=11')
            self.c.execute('UPDATE mes_work_order_operation_sources SET procurement_id=1 WHERE operation_id=12')
        with self.assertRaises(ProcurementConflict): self.apply(process_order=20)
        self.assertEqual(self.c.execute('SELECT status FROM procurements').fetchone()[0],'未手配')

    def test_completed_predecessor_without_handoff_guard(self):
        with self.c:
            self.c.execute("UPDATE mes_work_order_operations SET work_state='完了' WHERE id=11")
            self.c.execute('INSERT INTO mes_work_order_quantity_records VALUES(11,10,10,0,NULL)')
            self.c.execute('UPDATE mes_work_order_operation_sources SET procurement_id=99 WHERE operation_id=11')
            self.c.execute('UPDATE mes_work_order_operation_sources SET procurement_id=1 WHERE operation_id=12')
        with self.assertRaises(ProcurementConflict): self.apply(process_order=20)
        self.assertEqual(self.states()[1],'未着手')
        self.assertEqual(self.c.execute('SELECT status FROM procurements').fetchone()[0],'未手配')
