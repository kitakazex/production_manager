"""GUI8-D: canonical logistics state; synthetic fixtures only."""
import sqlite3
import unittest
from admin_mode import AdminMode
from admin_procurement import rollback_status
from procurement_conflicts import ProcurementConflict, check_individual_progress, check_additional_progress
from progress_logistics import STAGES, PERCENT, final_procurement, set_stage, canonical_stage
from progress_completion import projected_status, completed_procurement_ids
from progress_procurement_route import route_progress
from progress_direct_completion import complete_unstarted_operation
from progress_inferred_completion import plan_inference
from work_order_sources import SourceKey, read_source
from work_order_issue import issue_from_supply
from work_order_quantities import create_work_order_quantity_tables, quantity_totals, delete_quantity_record, WorkOrderQuantityError
from work_order_handoffs import create_work_order_handoff_tables, delete_handoff, WorkOrderHandoffError
from work_order_deliveries import create_work_order_delivery_tables, register_delivery, update_delivery, delete_delivery, delivery_summary, WorkOrderDeliveryError
from work_order_operations import update_order_operation_state, WorkOrderOperationError
import test_work_order_issue as issue_fixture
import ast
from pathlib import Path
from datetime import datetime

def database_class():
    tree=ast.parse((Path(__file__).resolve().parents[1]/"main.py").read_text(encoding="utf-8-sig"))
    cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=="Database")
    cls.body=[n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name in ("get_procurement","save_procurement")]
    ns=dict(sqlite3=sqlite3,datetime=datetime,canonical_stage=canonical_stage,check_individual_progress=check_individual_progress,check_additional_progress=check_additional_progress,ProcurementConflict=ProcurementConflict)
    exec(compile(ast.Module(body=ast.parse("from __future__ import annotations").body+[cls],type_ignores=[]),"main.py","exec"),ns)
    return ns["Database"]

DAY='2026-12-15'

class LogisticsTests(unittest.TestCase):
    def setUp(self):
        self.fixture=issue_fixture.IssueTests('test_four_types'); self.fixture.setUp(); self.addCleanup(self.fixture.doCleanups)
        self.c=self.fixture.c
        self.c.row_factory=sqlite3.Row
        for create in (create_work_order_quantity_tables,create_work_order_handoff_tables,create_work_order_delivery_tables): create(self.c)
        with self.c:
            self.c.execute('UPDATE parts SET quantity=10 WHERE id=2')
            self.c.execute("INSERT INTO procurements(part_id,process_order,procurement_type,processing_details,vendor,created_at,updated_at,planned_start_date,due_date) VALUES(2,20,'社内製作','検査','作業区A','t','t','2026-12-13','2026-12-14')")
        self.wid=self.fixture.issue(SourceKey('individual',2))
        self.ops=[r[0] for r in self.c.execute('SELECT id FROM mes_work_order_operations WHERE work_order_id=? ORDER BY process_order',(self.wid,))]
        self.pid=final_procurement(self.c,self.wid)['id']
        self.admin=AdminMode(); self.admin.set_enabled(True,confirmed=True)
        cls=database_class(); cls.save_procurement.__globals__.update(check_individual_progress=check_individual_progress,check_additional_progress=check_additional_progress,ProcurementConflict=ProcurementConflict)
        self.db=cls.__new__(cls); self.db.conn=self.c; self.db.admin_mode=self.admin
    def state(self): return final_procurement(self.c,self.wid)['status']
    def prepare(self,good=10,delivered=None):
        plan=plan_inference(self.c,self.ops[-1],10,DAY)
        complete_unstarted_operation(self.c,self.ops[-1],DAY,(DAY,10,good,10-good,0),inference_plan=plan)
        qty=good if delivered is None else delivered
        if qty: return register_delivery(self.c,self.wid,DAY,qty)
    def change(self,target,mode=None,expected=None):
        old=self.state() if expected is None else expected
        with self.c:
            self.c.execute('BEGIN IMMEDIATE')
            set_stage(self.c,self.pid,target,expected=old,mode=mode)
    def progress(self):
        rows=[dict(r) for r in self.c.execute('SELECT * FROM procurements WHERE part_id=2 AND route_id=0')]
        return route_progress(rows,completed_procurement_ids(self.c),{'未手配':0,'発注済':25},set()).percent
    def test_all_stages_from_single_row(self):
        self.prepare()
        for state,p in PERCENT.items():
            self.change(state)
            self.assertEqual(self.state(),state)
            self.assertEqual(self.progress(),p)
            self.assertEqual(projected_status('社内製作',state,True),state)
        self.assertEqual(delivery_summary(self.c,self.wid)['delivered'],10)
    def test_skip_with_shortage_without_fabricating_records(self):
        self.prepare(good=8)
        before=delivery_summary(self.c,self.wid)
        self.change('出庫済')
        self.assertEqual(self.progress(),100)
        self.assertEqual(before,delivery_summary(self.c,self.wid))
        self.assertEqual((before['delivered'],before['remaining'],before['defective_events']),(8,2,2))
        self.assertEqual(quantity_totals(self.c,self.ops[-1]),(10,8,2))
        self.assertIsNone(final_procurement(self.c,self.wid)['actual_received_date'])
    def test_all_defective_no_fictitious_delivery(self):
        self.prepare(good=0); self.change('出庫済')
        self.assertEqual(self.progress(),100)
        self.assertEqual(delivery_summary(self.c,self.wid)['delivered'],0)
        self.assertEqual(delivery_summary(self.c,self.wid)['remaining'],10)
    def test_incomplete_and_partial_delivery_protected(self):
        with self.assertRaises(ProcurementConflict): self.change('納入済')
        self.prepare(delivered=4)
        with self.assertRaises(ProcurementConflict): self.change('納入済')
        self.assertEqual(self.progress(),69)
        register_delivery(self.c,self.wid,DAY,6)
        self.change('納入済'); self.assertEqual(self.progress(),70)
    def test_admin_rollback_and_actual_protection(self):
        rid=self.prepare(); self.change('出庫済')
        qid=self.c.execute('SELECT id FROM mes_work_order_quantity_records WHERE operation_id=?',(self.ops[-1],)).fetchone()[0]
        hid=self.c.execute('SELECT id FROM mes_work_order_handoffs WHERE from_operation_id=?',(self.ops[0],)).fetchone()[0]
        for fn,err,args in [(delete_delivery,WorkOrderDeliveryError,(rid,)),(update_delivery,WorkOrderDeliveryError,(rid,DAY,9)),(delete_quantity_record,WorkOrderQuantityError,(qid,)),(delete_handoff,WorkOrderHandoffError,(hid,))]:
            with self.assertRaises(err): fn(self.c,*args)
        with self.assertRaises(WorkOrderOperationError): update_order_operation_state(self.c,self.ops[-1],'着手中',mode=self.admin,sync_procurement=True)
        with self.assertRaises(ProcurementConflict): self.change('発注済')
        rollback_status(self.c,self.pid,final_procurement(self.c,self.wid),'発注済',mode=self.admin,confirmed=True)
        self.assertEqual(self.progress(),69)
        delete_delivery(self.c,rid)
        self.assertEqual(delivery_summary(self.c,self.wid)['delivered'],0)
    def test_shared_procurement_save_path(self):
        self.prepare()
        data=dict(self.db.get_procurement(self.pid)); data['status']='検査済'
        self.db.save_procurement(data,self.pid,sync_tree_start=True)
        self.assertEqual(self.state(),'検査済'); self.assertEqual(self.progress(),80)
        data=dict(self.db.get_procurement(self.pid)); data['status']='出庫準備'
        self.db.save_procurement(data,self.pid,sync_tree_start=True)
        self.assertEqual(self.state(),'出庫準備'); self.assertEqual(self.progress(),90)
        self.change('出庫済'); self.assertEqual(self.db.get_procurement(self.pid)['status'],'出庫済')
    def test_nonfinal_and_stale_update_rejected(self):
        self.prepare()
        pid=self.c.execute('SELECT procurement_id FROM mes_work_order_operation_sources WHERE operation_id=?',(self.ops[0],)).fetchone()[0]
        data=dict(self.db.get_procurement(pid)); data['status']='検査済'
        with self.assertRaises(ProcurementConflict): self.db.save_procurement(data,pid,sync_tree_start=True)
        self.change('納入済')
        with self.assertRaises(ProcurementConflict): self.change('出庫済',expected='発注済')
        self.assertEqual(self.progress(),70)
    def test_additional_independent(self):
        self.prepare(); self.change('出庫済')
        route=self.fixture.f.add_ind()
        with self.c: self.c.execute("UPDATE procurements SET planned_start_date='2026-12-13',due_date='2026-12-14' WHERE part_id=1 AND route_id=?",(route,))
        wid=self.fixture.issue(SourceKey('individual_additional',1,route),'ADD')
        p=final_procurement(self.c,wid)
        self.assertEqual(p['status'],'未手配')
        oid=self.c.execute('SELECT id FROM mes_work_order_operations WHERE work_order_id=?',(wid,)).fetchone()[0]
        complete_unstarted_operation(self.c,oid,DAY,(DAY,3,3,0,0))
        register_delivery(self.c,wid,DAY,3)
        with self.c:
            self.c.execute('BEGIN IMMEDIATE'); set_stage(self.c,p['id'],'検査済',expected='発注済')
        self.assertEqual(final_procurement(self.c,wid)['status'],'検査済')
        self.assertEqual(self.progress(),100)
        self.assertEqual(self.c.execute('PRAGMA foreign_key_check').fetchall(),[])

    def test_ui_delivery_closes_only_after_all_good_delivered(self):
        self.prepare(good=8,delivered=0)
        register_delivery(self.c,self.wid,DAY,4,close_when_complete=True)
        self.assertEqual(self.progress(),69)
        register_delivery(self.c,self.wid,DAY,4,close_when_complete=True)
        self.assertEqual(self.state(),'納入済')
        self.assertEqual(self.progress(),70)
        self.assertEqual(delivery_summary(self.c,self.wid)['remaining'],2)
    def test_stock_alias_can_advance_and_rollback(self):
        self.prepare(); self.change('入庫済')
        with self.c:
            self.c.execute("UPDATE procurements SET status='入庫確認済' WHERE id=?",(self.pid,))
        self.assertEqual(self.progress(),85)
        self.assertEqual(projected_status('社内製作','入庫確認済',True),'入庫済')
        self.change('出庫準備'); self.assertEqual(self.progress(),90)
        self.change('入庫済',mode=self.admin); self.assertEqual(self.progress(),85)

    def test_delivery_refresh_projection_for_selected_bar_and_reverse(self):
        from progress_procurement_route import selected_route_progress, route_progress_text
        self.prepare(delivered=0)
        register_delivery(self.c,self.wid,DAY,10,close_when_complete=True)
        def bar():
            rows=[dict(r) for r in self.c.execute('SELECT * FROM procurements WHERE part_id=2 AND route_id=0')]
            ids=completed_procurement_ids(self.c)
            mapping={'未手配':0,'発注済':25}
            return (selected_route_progress(rows,ids,mapping,ids,selected_id=rows[0]['id'])[1].percent,route_progress_text(rows,ids,mapping,ids))
        self.assertEqual(bar(),(70,'通常：70%／納入済'))
        for state,pct in [('検査済',80),('入庫済',85),('出庫準備',90),('出庫済',100)]:
            data=dict(self.db.get_procurement(self.pid)); data['status']=state
            self.db.save_procurement(data,self.pid,sync_tree_start=True)
            self.assertEqual(bar(),(pct,f'通常：{pct}%／{state}'))
            self.assertEqual(self.state(),state)
