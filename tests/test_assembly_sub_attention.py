import unittest
from datetime import date
import test_assembly_completion as fixture
from assembly_attention import pending_sub_assys, assembly_warning
from assembly_actuals import update_assembly_state
from assembly_completion import preview_completion
from assembly_supply_actuals import update_supply_stage
from procurement_step_edit import progress_tree_status_choices

class SubAttentionTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixture.CompletionTests('test_explicit_deeming_all_and_isolation')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.c=self.fixture.c

    def pending(self):
        return pending_sub_assys(self.c,self.c.execute('SELECT * FROM production_orders').fetchall())

    def test_pending_same_serial_and_receipt(self):
        items=self.pending()
        self.assertEqual([(i['order_id'],i['stage']) for i in items[2]],[(1,'納入前')])
        self.assertEqual([i['order_id'] for i in items[4]],[3])
        update_assembly_state(self.c,1,'計画','完了',approved=preview_completion(self.c,1))
        self.assertEqual(self.pending()[2][0]['state'],'完了')
        update_supply_stage(self.c,1,'納入前','納入済')
        self.assertNotIn(2,self.pending())
        self.assertIn(4,self.pending())

    def test_pinned_target_after_master_change(self):
        update_assembly_state(self.c,1,'計画','完了',approved=preview_completion(self.c,1))
        update_supply_stage(self.c,1,'納入前','納入済')
        # Same serial later second Assy; pinned logistics cannot be reassigned.
        with self.c:
            self.c.execute("INSERT INTO assembly_process_masters(id,series,assembly_process,process_order,assembly_kind,created_at,updated_at) VALUES(3,'M','a2',30,'Assy','t','t')")
            self.c.execute("INSERT INTO production_orders(id,series,production_no,assembly_process,state,created_at,updated_at) VALUES(5,'M','A','ID-003','計画','t','t')")
            self.c.execute("UPDATE assembly_process_masters SET supply_to_master_id=3 WHERE id=1")
        self.assertNotIn(5,self.pending())
        self.assertNotIn(2,self.pending())

    def test_missing_row_never_jumps(self):
        with self.c: self.c.execute('DELETE FROM production_orders WHERE id=1')
        missing=self.pending()[2][0]
        self.assertIsNone(missing['order_id'])
        self.assertEqual(missing['stage'],'未確認')

    def test_date_warning_independent(self):
        row=dict(state='計画',assembly_start_date=None,parts_completion_date='2026-12-16')
        self.assertIn('Sub Assy集結遅れ（2件）',assembly_warning(row,0,date(2026,12,17),2))
        self.assertEqual(assembly_warning(row,0,date(2026,12,16),2),'')
        self.assertIn('部品集結遅れ',assembly_warning(row,1,date(2026,12,17),2))

    def test_tree_restricts_new_issue_but_preserves_existing(self):
        values=['未手配','発注済','納入済','検査済','入庫済','出庫準備','出庫済']
        self.assertEqual(progress_tree_status_choices(values,'発注済'),values[:5])
        for state in ('出庫準備','出庫済'):
            self.assertEqual(progress_tree_status_choices(values,state),[state])
        self.assertIn('旧状態',progress_tree_status_choices(values,'旧状態'))
