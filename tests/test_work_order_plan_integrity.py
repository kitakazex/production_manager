import ast
from pathlib import Path
import unittest
import test_work_order_issue as fixture
from work_order_sources import SourceKey, SourceError, read_source
from work_order_issue import issue_from_supply, issue_batch, supply_choices
from issue_recovery import repair_steps
from work_order_plan_view import operation_dates, can_expand_independent_route
from work_orders import register_work_order
from work_order_operations import register_order_operation


class WorkOrderPlanIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.IssueTests('test_four_types')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.c=self.f.c
        self.k=SourceKey('individual',2)

    def source(self):
        return read_source(self.c,self.k)

    def op(self,wid):
        return self.c.execute('SELECT id FROM mes_work_order_operations WHERE work_order_id=?',(wid,)).fetchone()[0]

    def test_missing_due_blocks_preview_and_issue(self):
        with self.c:
            self.c.execute('UPDATE procurements SET due_date=NULL WHERE part_id=2')
        self.assertIn('計画納期未設定',supply_choices(self.c,2)[0][4])
        self.assertIn('計画納期未設定',repair_steps(self.k,self.source(),conn=self.c)[0][1])
        with self.assertRaisesRegex(SourceError,'計画納期未設定'):
            self.f.issue(self.k)
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM mes_work_orders').fetchone()[0],0)

    def test_each_step_and_invalid_due_blocks(self):
        with self.c:
            self.c.execute("""INSERT INTO procurements(part_id,process_order,procurement_type,processing_details,vendor,created_at,updated_at)
              VALUES(2,20,'社内製作','検査','作業区A','t','t')""")
        self.assertIn('20工程：計画納期未設定',supply_choices(self.c,2)[0][4])
        with self.c:
            self.c.execute("UPDATE procurements SET due_date='2026-99-99' WHERE part_id=2 AND process_order=20")
        self.assertIn('計画納期の形式不正',supply_choices(self.c,2)[0][4])
        with self.c:
            self.c.execute("UPDATE procurements SET due_date='2026-12-12',planned_start_date='2026-12-13' WHERE part_id=2 AND process_order=20")
        self.assertIn('着手予定日が計画納期より後',supply_choices(self.c,2)[0][4])

    def test_batch_eligible_and_atomic_guard(self):
        bulk=SourceKey('bulk',1)
        with self.c:
            self.c.execute('UPDATE procurements SET due_date=NULL WHERE part_id=2')
        source=self.source()
        self.assertTrue(supply_choices(self.c,2)[0][4])
        self.assertFalse(supply_choices(self.c,-1)[0][4])
        b=(bulk,read_source(self.c,bulk),'bulk',6,'')
        with self.assertRaisesRegex(SourceError,'計画納期未設定'):
            issue_batch(self.c,[b,(self.k,source,'individual',source['quantity'],'')])
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM mes_work_orders').fetchone()[0],0)
        self.assertEqual(len(issue_batch(self.c,[b])),1)

    def test_plan_copy_and_live_display_no_record_rewrite(self):
        wid=self.f.issue(self.k)
        oid=self.op(wid)
        dates=operation_dates(self.c,oid)
        self.assertEqual((dates.start,dates.finish,dates.linked),('2026-12-10','2026-12-12',True))
        with self.c:
            self.c.execute("UPDATE procurements SET planned_start_date='2026-12-11',due_date='2026-12-15' WHERE part_id=2")
        dates=operation_dates(self.c,oid)
        self.assertEqual((dates.start,dates.finish),('2026-12-11','2026-12-15'))
        self.assertEqual((dates.recorded_start,dates.recorded_finish),('2026-12-10','2026-12-12'))
        self.assertIn('発行時の保存日程',dates.tooltip())

    def test_due_only_allowed_and_late_start_visible(self):
        with self.c:
            self.c.execute('UPDATE procurements SET planned_start_date=NULL WHERE part_id=2')
        wid=self.f.issue(self.k)
        oid=self.op(wid)
        self.assertIsNone(operation_dates(self.c,oid).start)
        with self.c:
            self.c.execute("UPDATE procurements SET planned_start_date='2026-12-09' WHERE part_id=2")
        self.assertEqual(operation_dates(self.c,oid).start,'2026-12-09')
        self.assertIsNone(operation_dates(self.c,oid).recorded_start)

    def test_additional_independent_dates(self):
        route=self.f.f.add_ind()
        key=SourceKey('individual_additional',1,route)
        self.assertIn('計画納期未設定',supply_choices(self.c,1)[1][4])
        with self.c:
            self.c.execute("UPDATE procurements SET planned_start_date='2026-12-20',due_date='2026-12-21' WHERE part_id=1 AND route_id=?",(route,))
        wid=self.f.issue(key)
        dates=operation_dates(self.c,self.op(wid))
        self.assertEqual((dates.start,dates.finish),('2026-12-20','2026-12-21'))

    def test_independent_expansion_visibility_and_dates(self):
        wid=register_work_order(self.c,'standalone','P-200',1)
        self.assertFalse(can_expand_independent_route(self.c,None))
        self.assertTrue(can_expand_independent_route(self.c,wid))
        oid=register_order_operation(self.c,wid,10,'工程','社内','A')
        self.assertFalse(can_expand_independent_route(self.c,wid))
        self.assertFalse(operation_dates(self.c,oid).linked)
        linked=self.f.issue(self.k)
        self.assertFalse(can_expand_independent_route(self.c,linked))
        bulk=self.f.issue(SourceKey('bulk',1),'bulk')
        self.assertFalse(can_expand_independent_route(self.c,bulk))
        self.assertFalse(operation_dates(self.c,self.op(bulk)).linked)

    def test_gui_wiring(self):
        tree=ast.parse((Path(__file__).resolve().parents[1]/'main.py').read_text(encoding='utf-8'))
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='WorkOrdersWidget')
        refresh=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='refresh_operations')
        self.assertIn('operation_dates(',ast.unparse(refresh))
        self.assertIn('can_expand_independent_route(',ast.unparse(refresh))
