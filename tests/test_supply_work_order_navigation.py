import unittest
from datetime import date
from assembly_attention import pending_parts, pending_sub_assys
from assembly_actuals import update_assembly_state
from assembly_completion import preview_completion
from assembly_supply_actuals import update_supply_stage
from procurement_step_edit import progress_tree_status_choices
from procurement_conflicts import ProcurementConflict
from supply_work_order_navigation import work_order_targets
from work_order_sources import SourceKey
from work_order_deliveries import delivery_summary
from progress_completion import completed_procurement_ids
from progress_linked_rollback import linked_operation
import test_progress_logistics as logistics
import test_assembly_completion as assembly
from test_assembly_attention import row


class NavigationTests(unittest.TestCase):
    def setUp(self):
        self.f=logistics.LogisticsTests('test_all_stages_from_single_row')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.c=self.f.c

    def test_selected_part_and_exact_step(self):
        target,=work_order_targets(self.c,2)
        self.assertEqual((target.work_order_id,target.operation_id),(self.f.wid,self.f.ops[-1]))
        first=self.c.execute('SELECT procurement_id FROM mes_work_order_operation_sources WHERE operation_id=?',(self.f.ops[0],)).fetchone()[0]
        target,=work_order_targets(self.c,2,first)
        self.assertEqual(target.operation_id,self.f.ops[0])
        self.assertEqual(work_order_targets(self.c,1,first),())
        self.assertEqual(work_order_targets(self.c,2,9999),())

    def test_bulk_covered_normal_and_additional_isolation(self):
        route=self.f.fixture.f.add_ind()
        with self.c:
            self.c.execute("UPDATE procurements SET planned_start_date='2026-12-13',due_date='2026-12-14' WHERE part_id=1 AND route_id=?",(route,))
        wid=self.f.fixture.issue(SourceKey('individual_additional',1,route),'ADD')
        target,=work_order_targets(self.c,1)
        self.assertEqual((target.work_order_id,target.route_id),(wid,route))
        self.assertEqual(work_order_targets(self.c,2)[0].work_order_id,self.f.wid)

    def test_intermediate_tree_edit_cannot_create_logistics(self):
        pid=self.c.execute('SELECT procurement_id FROM mes_work_order_operation_sources WHERE operation_id=?',(self.f.ops[0],)).fetchone()[0]
        data=dict(self.f.db.get_procurement(pid))
        old=data['status']
        data['status']='入庫済'
        with self.assertRaisesRegex(ProcurementConflict,'加工途中'):
            self.f.db.save_procurement(data,pid,sync_tree_start=True)
        self.assertEqual(self.f.db.get_procurement(pid)['status'],old)
        self.assertEqual(linked_operation(self.c,pid)[3],'未着手')
        self.assertEqual(progress_tree_status_choices(['未手配','発注済','納入済','入庫済'],'未手配',linked_intermediate=True),['未手配','発注済'])
        self.assertEqual(progress_tree_status_choices(['未手配','発注済','入庫済'],'入庫済',linked_intermediate=True),['入庫済'])

    def test_shared_final_stage_and_quantities(self):
        self.f.prepare()
        for state,percent in [('納入済',70),('入庫済',85)]:
            data=dict(self.f.db.get_procurement(self.f.pid)); data['status']=state
            self.f.db.save_procurement(data,self.f.pid,sync_tree_start=True)
            self.assertEqual(self.f.state(),state)
            self.assertEqual(self.f.progress(),percent)
        before=delivery_summary(self.c,self.f.wid)
        self.f.change('出庫済')
        self.assertEqual(self.f.progress(),100)
        self.assertEqual(delivery_summary(self.c,self.f.wid),before)


class SupplyVisibilityTests(unittest.TestCase):
    def test_received_parts_present_until_issue_without_false_collection_warning(self):
        states=['未手配','納入済','検査済','入庫済','出庫準備','出庫済']
        rows=[row(i,s) for i,s in enumerate(states,1)]
        self.assertEqual([p['part_id'] for p in pending_parts(rows,{})[1]],[1])
        self.assertEqual([p['part_id'] for p in pending_parts(rows,{},include_unissued=True)[1]],[1,2,3,4,5])
        rows += [row(6,'出庫済'),row(6,'入庫済',route=7,seq=20)]
        self.assertEqual(pending_parts(rows,{},include_unissued=True)[1][-1]['checks'],[('追加(ID:7)','入庫済')])

    def test_sub_assy_visible_to_issue_and_only_original_warning(self):
        f=assembly.CompletionTests('test_explicit_deeming_all_and_isolation')
        f.setUp(); self.addCleanup(f.doCleanups)
        c=f.c
        def pending(**kwargs):
            return pending_sub_assys(c,c.execute('SELECT * FROM production_orders').fetchall(),**kwargs)
        update_assembly_state(c,1,'計画','完了',approved=preview_completion(c,1))
        for state in ('納入済','入庫済','出庫準備'):
            old='納入前' if state=='納入済' else ('納入済' if state=='入庫済' else '入庫済')
            update_supply_stage(c,1,old,state)
            self.assertNotIn(2,pending())
            self.assertEqual(pending(include_unissued=True)[2][0]['stage'],state)
        update_supply_stage(c,1,'出庫準備','出庫済')
        self.assertNotIn(2,pending(include_unissued=True))
        self.assertIn(4,pending(include_unissued=True))
