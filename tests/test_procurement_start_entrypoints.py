"""Verify procurement editors share start synchronization; tree edits are plan-only."""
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
                flag = 'tree_plan_only' if clsname == 'ProgressTreeWidget' else 'sync_tree_start'
                self.assertTrue(any(k.arg==flag and isinstance(k.value,ast.Constant) and k.value.value is True for k in calls[0].keywords))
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

    def test_tree_blocks_state_changes_with_or_without_link(self):
        with self.c:
            self.c.execute('DELETE FROM mes_work_order_operation_sources WHERE procurement_id=2')
            self.c.execute('DELETE FROM mes_work_order_sources WHERE part_id=2')
        for pid in (1,2):
            before=dict(self.db.get_procurement(pid))
            for state in ('発注済','納入済','検査済','入庫済','出庫準備','出庫済'):
                with self.subTest(pid=pid,state=state):
                    data=dict(before,status=state)
                    if data['status']==before['status']: continue
                    with self.assertRaisesRegex(ProcurementConflict,'参照|変更できません'):
                        self.db.save_procurement(data,pid,tree_plan_only=True)
                    self.assertEqual(dict(self.db.get_procurement(pid)),before)
        self.assertEqual(self.states(),['未着手','未着手'])

    def test_tree_allows_notes_and_schedule_without_progress_change(self):
        before=dict(self.db.get_procurement(1))
        data=dict(before,notes='tree memo',due_date='2027-01-20')
        self.db.save_procurement(data,1,tree_plan_only=True)
        after=dict(self.db.get_procurement(1))
        self.assertEqual((after['status'],after['actual_received_date']),(before['status'],before['actual_received_date']))
        self.assertEqual((after['notes'],after['due_date']),('tree memo','2027-01-20'))
        self.assertEqual(self.states(),['未着手','未着手'])

    def test_tree_keeps_old_raw_state_and_receipt(self):
        with self.c:
            self.c.execute("UPDATE procurements SET status='入庫確認済',actual_received_date='2026-12-10' WHERE id=1")
        before=dict(self.db.get_procurement(1))
        self.db.save_procurement(dict(before,notes='keep'),1,tree_plan_only=True)
        after=dict(self.db.get_procurement(1))
        self.assertEqual((after['status'],after['actual_received_date']),('入庫確認済','2026-12-10'))
        with self.assertRaises(ProcurementConflict):
            self.db.save_procurement(dict(after,actual_received_date='2026-12-11'),1,tree_plan_only=True)
        self.assertEqual(dict(self.db.get_procurement(1)),after)

    def test_tree_rejects_stale_state_and_admin_rollback(self):
        from types import SimpleNamespace
        data=dict(self.db.get_procurement(1))
        self.save(status='発注済')
        self.db.admin_mode=SimpleNamespace(enabled=True)
        before=dict(self.db.get_procurement(1))
        with self.assertRaises(ProcurementConflict):
            self.db.save_procurement(dict(data,notes='stale'),1,tree_plan_only=True)
        with self.assertRaises(ProcurementConflict):
            self.db.save_procurement({'_admin_rollback':(before,'未手配')},1,tree_plan_only=True)
        self.assertEqual(dict(self.db.get_procurement(1)),before)
        self.assertEqual(self.states(),['着手中','未着手'])

    def test_tree_dialog_projects_completed_status_but_disables_selection(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from progress_completion import projected_status
        tree=ast.parse((Path(__file__).resolve().parents[1]/'main.py').read_text(encoding='utf-8-sig'))
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='ProcurementDialog')
        fn=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='_update_status_labels')
        ns={'projected_status':projected_status,'completed_procurement_ids':lambda _: {1}}
        exec(compile(ast.Module(body=[fn],type_ignores=[]),'main.py','exec'),ns)
        row=dict(self.db.get_procurement(1))
        widget=SimpleNamespace(tree_edit=True,original_row=row,status=Mock(),db=self.db)
        ns['_update_status_labels'](widget)
        widget.status.addItem.assert_called_once_with('完了')
        widget.status.setEnabled.assert_called_once_with(False)
