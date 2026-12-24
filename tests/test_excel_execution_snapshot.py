"""Read-only shared workbook projections using actual MES registration services."""
import unittest
from datetime import date
from types import SimpleNamespace
import test_bulk_allocation as bulk_fixture
import test_assembly_completion as assembly_fixture
from excel_execution_snapshot import bulk_frames, assembly_frames, execution_frames, REFERENCE_HEADER
from bulk_progress_view import bulk_progress_view
from bulk_issue import ensure_bulk_issue_schema, issue_index, register_issue, issue_snapshot, cancel_issue
from bulk_allocation import cancel_allocation, allocation_snapshot
from work_order_sources import SourceKey
from progress_direct_completion import complete_unstarted_operation
from work_order_deliveries import register_delivery
from assembly_actuals import update_assembly_state
from assembly_completion import preview_completion
from assembly_supply_actuals import update_supply_stage

TODAY=date(2026,12,17)


class BulkExportTests(unittest.TestCase):
    def setUp(self):
        self.f=bulk_fixture.AllocationTests('test_partial_and_cap')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.c=self.f.c
        ensure_bulk_issue_schema(self.c)

    def frames(self):
        orders,_=bulk_progress_view(self.c)
        before=list(self.c.iterdump())
        result=bulk_frames(self.c,orders,issue_index(self.c))
        self.assertEqual(before,list(self.c.iterdump()))
        return result

    def test_supply_demand_and_history_separate(self):
        a=self.f.allocate(self.f.a,2)
        b=self.f.allocate(self.f.b,1)
        i=register_issue(self.c,a,'2026-12-15',1,expected=issue_snapshot(self.c,a))
        cancelled=register_issue(self.c,a,'2026-12-16',1,expected=issue_snapshot(self.c,a))
        row=self.c.execute('SELECT allocation_id,issued_on,quantity,created_at FROM bulk_allocation_issues WHERE id=?',(cancelled,)).fetchone()
        cancel_issue(self.c,cancelled,expected=row,reason='訂正',mode=self.f.admin)
        row=self.c.execute('SELECT bulk_order_id,work_order_id,part_id,quantity,created_at FROM bulk_allocations WHERE id=?',(b,)).fetchone()
        cancel_allocation(self.c,b,expected=row,reason='引当取消',mode=self.f.admin)
        frames=self.frames()
        plan=frames['まとめ手配'].iloc[0]
        self.assertEqual(tuple(plan[k] for k in ('手配数量','指示済数量','納品累計','引当済数量','未引当納品数量','出庫済数量')),(6,6,4,2,2,1))
        work=frames['まとめ手配製作指示'].iloc[0]
        self.assertEqual(tuple(work[k] for k in ('最終工程良品数量','不良累計','納品累計','未納数量','引当済数量','未引当納品数量')),(6,0,4,2,2,2))
        demands=frames['まとめ手配要求元'].set_index('部品ID')
        self.assertEqual(tuple(demands.loc[self.f.a,k] for k in ('引当済数量','出庫済数量','引当済未出庫数量')),(2,1,1))
        self.assertEqual(tuple(demands.loc[self.f.b,k] for k in ('引当済数量','出庫済数量')),(0,0))
        history=frames['引当履歴'].set_index('引当ID')
        self.assertEqual((history.loc[b,'状態'],history.loc[b,'取消理由']),('取消済','引当取消'))
        shipment=frames['出庫履歴'].set_index('出庫ID')
        self.assertEqual((shipment.loc[i,'状態'],shipment.loc[cancelled,'状態'],shipment.loc[cancelled,'取消理由']),('有効','取消済','訂正'))
        for frame in frames.values():
            self.assertIn(REFERENCE_HEADER,frame.columns)

    def test_bulk_addition_is_not_ordinary_supply(self):
        import pandas as pd
        aid=self.f.f.f.add_bulk()
        wid=self.f.f.issue(SourceKey('bulk_additional',aid),no='WO-PLUS')
        op=self.c.execute('SELECT id FROM mes_work_order_operations WHERE work_order_id=?',(wid,)).fetchone()[0]
        complete_unstarted_operation(self.c,op,'2026-12-15',('2026-12-15',2,2,0,0))
        register_delivery(self.c,wid,'2026-12-15',2)
        frames=self.frames()
        plans=frames['まとめ手配'].set_index('手配種別')
        self.assertEqual((plans.loc['通常','納品累計'],plans.loc['追加','納品累計']),(4,2))
        self.assertTrue(pd.isna(plans.loc['追加','引当済数量']))
        self.assertTrue(pd.isna(plans.loc['追加','出庫済数量']))
        work=frames['まとめ手配製作指示'].set_index('製作指示番号')
        self.assertEqual(work.loc['WO-PLUS','追加経路ID'],aid)
        self.assertTrue(pd.isna(work.loc['WO-PLUS','未引当納品数量']))
        self.assertEqual(sum(frames['まとめ手配要求元']['引当済数量']),0)

    def test_multiple_legacy_instructions_export_as_distinct_rows(self):
        # Existing issue is 6/6; legacy fixture permits split only inside cap.
        # Two source records can exist in historical DBs: preserve identities, not infer allocation.
        self.c.execute("INSERT INTO mes_work_orders(work_order_no,part_no,planned_quantity,created_at) VALUES('WO-LEGACY','TEST-PART',1,'t')")
        wid=self.c.execute("SELECT id FROM mes_work_orders WHERE work_order_no='WO-LEGACY'").fetchone()[0]
        self.c.execute("INSERT INTO mes_work_order_sources(work_order_id,kind,bulk_order_id,snapshot_json) VALUES(?,'bulk',1,'{}')",(wid,))
        frames=self.frames()
        self.assertEqual(set(frames['まとめ手配製作指示']['製作指示番号']),{'WO-1','WO-LEGACY'})
        self.assertEqual(frames['まとめ手配'].iloc[0]['指示済数量'],7)
        self.assertEqual(frames['まとめ手配'].iloc[0]['未指示数量'],0)
        self.assertEqual(frames['まとめ手配'].iloc[0]['判定'],'指示数量超過 1個')


class AssemblyExportTests(unittest.TestCase):
    def setUp(self):
        self.f=assembly_fixture.CompletionTests('test_explicit_deeming_all_and_isolation')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.c=self.f.c

    def frames(self):
        before=list(self.c.iterdump())
        frames=execution_frames(self.c,TODAY)
        self.assertEqual(before,list(self.c.iterdump()))
        return frames

    def test_pending_and_confirmed_supply(self):
        self.c.execute("UPDATE production_orders SET parts_completion_date='2026-12-15',assembly_start_date='2026-12-16'")
        self.c.commit()
        frames=self.frames()
        actuals=frames['組立実績'].set_index(['製番','組立工程ID'])
        self.assertIn('組立着手遅れ',actuals.loc[('A','ID-002'),'判定'])
        self.assertIn('Sub Assy集結遅れ',actuals.loc[('A','ID-002'),'判定'])
        checks=frames['組立供給品確認']
        self.assertEqual(set(checks.query("供給品区分 == 'Sub Assy'")['製番']),{'A','B'})
        update_assembly_state(self.c,1,'計画','完了',approved=preview_completion(self.c,1))
        update_supply_stage(self.c,1,'納入前','納入済')
        frames=self.frames()
        actuals=frames['組立実績'].set_index(['製番','組立工程ID'])
        self.assertEqual(actuals.loc[('A','ID-001'),'Sub Assy物流状態'],'納入済 (70%)')
        self.assertTrue(actuals.loc[('A','ID-001'),'確定供給先'].startswith('A / ID-002'))
        self.assertEqual(actuals.loc[('A','ID-002'),'要確認Sub Assy数'],0)
        self.assertEqual(actuals.loc[('B','ID-002'),'要確認Sub Assy数'],1)

    def test_deemed_and_other_serial_protection(self):
        update_assembly_state(self.c,2,'計画','完了',approved=preview_completion(self.c,2))
        frames=self.frames()
        actuals=frames['組立実績'].set_index(['製番','組立工程ID'])
        self.assertEqual(actuals.loc[('A','ID-001'),'Sub Assy物流状態'],'出庫済 (100%)')
        self.assertIn('見なし履歴あり',actuals.loc[('A','ID-002'),'判定'])
        self.assertEqual(actuals.loc[('B','ID-001'),'状態'],'計画')
        h=frames['組立見なし履歴']
        self.assertEqual(len(h),4)
        self.assertEqual(set(h['製番']),{'A'})
        self.assertEqual(set(h['供給品区分']),{'部品手配','Sub Assy'})

    def test_no_bulk_tables_data_stable_headers(self):
        frames=self.frames()
        for sheet in ('まとめ手配','まとめ手配製作指示','まとめ手配要求元','引当履歴','出庫履歴','組立見なし履歴'):
            self.assertTrue(frames[sheet].empty)
            self.assertIn(REFERENCE_HEADER,frames[sheet].columns)
