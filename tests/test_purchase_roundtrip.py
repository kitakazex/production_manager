import ast
from pathlib import Path
import sqlite3
import unittest
from admin_mode import AdminMode
from procurement_conflicts import check_individual_progress, check_additional_progress, ProcurementConflict
from work_order_operations import update_order_operation_state
from test_additional_procurement_schema import database_class
from test_db_fixture import make_test_db

class PurchaseRoundtripTests(unittest.TestCase):
    def setUp(self):
        self.c = make_test_db(row_factory=sqlite3.Row)
        self.addCleanup(self.c.close)
        cls = database_class()
        cls.save_procurement.__globals__.update(check_individual_progress=check_individual_progress, check_additional_progress=check_additional_progress, ProcurementConflict=ProcurementConflict)
        self.db = cls.__new__(cls); self.db.conn = self.c
        self.db.admin_mode = AdminMode(); self.db.admin_mode.set_enabled(True, confirmed=True)
        self.c.executescript('''UPDATE procurements SET procurement_type='部品購入' WHERE id=1;
        CREATE TABLE mes_work_order_operations(id,work_order_id,process_order,process_name,owner_kind,owner_name,work_state,completed_on);
        CREATE TABLE mes_work_order_sources(work_order_id,kind,part_id,route_id);
        CREATE TABLE mes_work_order_operation_sources(operation_id,procurement_id,source_process_order);
        CREATE TABLE mes_work_order_quantity_records(operation_id,processed_qty,good_qty,defective_qty,deleted_at);
        CREATE TABLE mes_work_order_handoffs(from_operation_id,to_operation_id,handed_qty,deleted_at);
        CREATE TABLE mes_work_order_deliveries(work_order_id,delivered_qty,deleted_at);
        INSERT INTO mes_work_order_operations VALUES(11,1,10,'購入','社外','A','未着手',NULL);
        INSERT INTO mes_work_order_sources VALUES(1,'individual',1,0);
        INSERT INTO mes_work_order_operation_sources VALUES(11,1,10);''')
    def assert_states(self, p, o):
        self.assertEqual(self.db.get_procurement(1)['status'],p)
        self.assertEqual(next(r['procurement_status'] for r in self.db.progress_tree_rows() if r['procurement_id']==1),p)
        self.assertEqual(self.c.execute('SELECT work_state FROM mes_work_order_operations WHERE id=11').fetchone()[0],o)
    def start(self):
        data=dict(self.db.get_procurement(1)); data['status']='発注済'; self.db.save_procurement(data,1,sync_tree_start=True)
    def rollback(self):
        self.db.save_procurement({'_admin_rollback':(dict(self.db.get_procurement(1)),'未手配')},1,sync_tree_start=True)
    def test_purchase_forward_and_reverse(self):
        self.start(); self.assert_states('発注済','着手中'); self.rollback(); self.assert_states('未手配','未着手')
        update_order_operation_state(self.c,11,'着手中',mode=self.db.admin_mode,sync_procurement=True)
        self.assert_states('発注済','着手中')
        update_order_operation_state(self.c,11,'未着手',mode=self.db.admin_mode,sync_procurement=True)
        self.assert_states('未手配','未着手')
    def test_legacy_split_rollback_preserved(self):
        self.start()
        with self.c:
            self.c.execute("INSERT INTO mes_work_order_sources VALUES(2,'individual',1,0)")
            self.c.execute("INSERT INTO mes_work_order_operations VALUES(12,2,10,'購入','社外','A','未着手',NULL)")
            self.c.execute('INSERT INTO mes_work_order_operation_sources VALUES(12,1,10)')
        with self.assertRaises(ProcurementConflict): self.rollback()
        self.assert_states('発注済','着手中')
