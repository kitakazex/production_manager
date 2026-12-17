"""Verify all interactive existing-step editors opt into the same transaction."""
import ast
from pathlib import Path
import sqlite3
import unittest
from test_db_fixture import make_test_db
from test_additional_procurement_schema import database_class
from procurement_conflicts import check_individual_progress, check_additional_progress, ProcurementConflict

class ProcurementStartEntryTests(unittest.TestCase):
    def setUp(self):
        self.c=make_test_db(row_factory=sqlite3.Row)
        self.addCleanup(self.c.close)
        cls=database_class()
        cls.save_procurement.__globals__.update(check_individual_progress=check_individual_progress,
            check_additional_progress=check_additional_progress, ProcurementConflict=ProcurementConflict)
        self.db=cls.__new__(cls); self.db.conn=self.c
        self.c.executescript('''
        UPDATE procurements SET procurement_type='部品購入' WHERE id=1;
        CREATE TABLE mes_work_order_operations(id,work_order_id,process_order,process_name,owner_kind,owner_name,work_state,completed_on);
        CREATE TABLE mes_work_order_sources(work_order_id,kind,part_id,route_id);
        CREATE TABLE mes_work_order_operation_sources(operation_id,procurement_id,source_process_order);
        CREATE TABLE mes_work_order_quantity_records(operation_id,processed_qty,good_qty,defective_qty,deleted_at);
        CREATE TABLE mes_work_order_handoffs(from_operation_id,to_operation_id,handed_qty,deleted_at);
        INSERT INTO mes_work_order_operations VALUES(11,1,10,'購入','社外','A','未着手',NULL),(21,2,10,'購入','社外','A','未着手',NULL);
        INSERT INTO mes_work_order_sources VALUES(1,'individual',1,0),(2,'individual',2,0);
        INSERT INTO mes_work_order_operation_sources VALUES(11,1,10),(21,2,10);
        ''')
    def save(self, **kw):
        data=dict(self.db.get_procurement(1)); data.update(kw)
        self.db.save_procurement(data,1,sync_tree_start=True)
    def states(self):
        return [r[0] for r in self.c.execute('SELECT work_state FROM mes_work_order_operations ORDER BY id')]
    def test_existing_editors_use_shared_path(self):
        tree=ast.parse((Path(__file__).resolve().parents[1]/'main.py').read_text(encoding='utf-8-sig'))
        for clsname,method in [('ProcurementsWidget','edit_item'),('ProcurementsWidget','edit_issue_step'),('ProgressTreeWidget','edit_procurement')]:
            with self.subTest(method=method):
                cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name==clsname)
                fn=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name==method)
                calls=[n for n in ast.walk(fn) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=='save_procurement']
                self.assertEqual(len(calls),1)
                self.assertTrue(any(k.arg=='sync_tree_start' and isinstance(k.value,ast.Constant) and k.value.value is True for k in calls[0].keywords))
    def test_purchase_edit(self):
        self.save(status='発注済')
        self.assertEqual(self.states(),['着手中','未着手'])
        self.assertEqual(self.db.get_procurement(1)['status'],'発注済')
    def test_rollback_on_bad_link(self):
        with self.c: self.c.execute('UPDATE mes_work_order_sources SET part_id=2 WHERE work_order_id=1')
        with self.assertRaises(ProcurementConflict): self.save(status='発注済')
        self.assertEqual(self.states(),['未着手','未着手'])
        self.assertEqual(self.db.get_procurement(1)['status'],'未手配')
    def test_notes_only_does_not_start(self):
        self.save(notes='memo')
        self.assertEqual(self.states(),['未着手','未着手'])
    def test_completed_preserved(self):
        with self.c: self.c.execute("UPDATE mes_work_order_operations SET work_state='完了',completed_on='2026-12-10' WHERE id=11")
        self.save(status='発注済')
        self.assertEqual(self.states(),['完了','未着手'])
        self.assertEqual(self.c.execute('SELECT completed_on FROM mes_work_order_operations WHERE id=11').fetchone()[0],'2026-12-10')
