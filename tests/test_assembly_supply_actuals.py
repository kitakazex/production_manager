import sqlite3
import unittest
from types import SimpleNamespace
from test_additional_procurement_schema import database_class
from assembly_actuals import update_assembly_state
from assembly_supply_actuals import (update_supply_stage, supply_records, resolve_supply_target)
from common_progress_master import STATUS_PROGRESS
from procurement_step_edit import edit_choices

class SupplyTests(unittest.TestCase):
    def setUp(self):
        cls = database_class()
        self.db = cls.__new__(cls)
        self.c = self.db.conn = sqlite3.connect(':memory:')
        self.c.row_factory = sqlite3.Row
        self.addCleanup(self.c.close)
        self.db.create_schema()
        self.c.executescript("""
        INSERT INTO assembly_process_masters(id,series,assembly_process,process_order,assembly_kind,created_at,updated_at)
            VALUES(1,'M','s',10,'Sub Assy','t','t'),(2,'M','a',20,'Assy','t','t'),(3,'M','b',30,'Assy','t','t');
        UPDATE assembly_process_masters SET supply_to_master_id=2 WHERE id=1;
        INSERT INTO production_orders(id,series,production_no,assembly_process,state,created_at,updated_at)
            VALUES(1,'M','A','ID-001','計画','t','t'),(2,'M','A','ID-002','計画','t','t'),
            (3,'M','B','ID-001','完了','t','t'),(4,'M','B','ID-002','計画','t','t'),
            (5,'M','A','ID-003','計画','t','t');
        """)
        self.admin = SimpleNamespace(enabled=True)
    def test_migration_and_fixed_progress(self):
        self.c.execute("UPDATE choice_masters SET progress_percent=65 WHERE value='納入済' AND category='status'")
        self.c.execute("INSERT INTO choice_masters(category,value,sort_order,created_at,updated_at) VALUES('procurement_type','加工',99,'t','t')")
        self.c.commit()
        before = [tuple(r) for r in self.c.execute('SELECT * FROM production_orders')]
        self.db.create_schema()
        self.assertEqual(before,[tuple(r) for r in self.c.execute('SELECT * FROM production_orders')])
        m={r['value']:r['progress_percent'] for r in self.db.list_choice_master('status')}
        self.assertEqual([m[v] for v in ('納入済','検査済','入庫済','出庫準備','出庫済')],[70,80,85,90,100])
        self.assertIsNone(m['着手中'])
        self.assertIn('加工',self.db.master_values('procurement_type'))
        self.assertEqual(STATUS_PROGRESS['納入済'],70)
        self.assertEqual(edit_choices(None,['部品購入','加工','社内製作','社外製作'])[1:],[(v,v) for v in ('部品購入','社内製作','社外製作')])
    def test_completion_required_and_same_serial(self):
        with self.assertRaises(ValueError): update_supply_stage(self.c,1,'納入前','納入済')
        self.assertEqual(supply_records(self.c),{})
        update_assembly_state(self.c,1,'計画','完了')
        self.assertEqual(resolve_supply_target(self.c,1),2)
        self.assertEqual(resolve_supply_target(self.c,3),4)
        self.assertTrue(update_supply_stage(self.c,1,'納入前','出庫済',expected_target=2))
        self.assertEqual(supply_records(self.c),{1:(2,'出庫済')})
        self.assertEqual(self.c.execute('SELECT state FROM production_orders WHERE id=2').fetchone()[0],'計画')
    def test_master_changes_do_not_redirect(self):
        update_assembly_state(self.c,1,'計画','完了')
        update_supply_stage(self.c,1,'納入前','納入済')
        self.c.execute('UPDATE assembly_process_masters SET supply_to_master_id=3 WHERE id=1')
        self.c.commit()
        update_supply_stage(self.c,1,'納入済','検査済')
        self.assertEqual(supply_records(self.c)[1],(2,'検査済'))
    def test_rollback_and_protection(self):
        update_assembly_state(self.c,1,'計画','完了')
        update_supply_stage(self.c,1,'納入前','入庫済')
        with self.assertRaises(ValueError): update_supply_stage(self.c,1,'入庫済','納入前')
        with self.assertRaises(sqlite3.IntegrityError): update_assembly_state(self.c,1,'完了','計画',mode=self.admin)
        with self.assertRaises(sqlite3.IntegrityError):
            with self.c: self.c.execute('DELETE FROM production_orders WHERE id=2')
        update_supply_stage(self.c,1,'入庫済','納入前',mode=self.admin)
        update_assembly_state(self.c,1,'完了','計画',mode=self.admin)
        self.assertEqual(supply_records(self.c)[1],(2,'納入前'))
    def test_missing_destination_and_stale(self):
        with self.c: self.c.execute('DELETE FROM production_orders WHERE id=4')
        with self.assertRaises(ValueError): update_supply_stage(self.c,3,'納入前','納入済')
        update_assembly_state(self.c,1,'計画','完了')
        with self.assertRaises(ValueError): update_supply_stage(self.c,1,'納入前','納入済',expected_target=4)
        self.assertEqual(supply_records(self.c),{})
    def test_standard_master_protection(self):
        row = next(r for r in self.db.list_choice_master('status') if r['value']=='検査済')
        with self.assertRaises(ValueError): self.db.save_choice_master('status','検査済',20,60,item_id=row['id'])
        with self.assertRaises(ValueError): self.db.delete_choice_master(row['id'])
        self.db.save_choice_master('status','検査済',77,80,item_id=row['id'])
        self.assertEqual(next(r for r in self.db.list_choice_master('status') if r['value']=='検査済')['sort_order'],77)
