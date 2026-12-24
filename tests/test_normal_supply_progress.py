import ast
from pathlib import Path
import unittest

from common_progress_master import STATUS_PROGRESS
from progress_procurement_route import (
    normal_part_progress_index, order_progress_index, aggregate_progress,
    selected_route_progress,
)


def step(pid, part=1, state='発注済', route=0, seq=None):
    return dict(id=pid, part_id=part, status=state, route_id=route,
                is_additional=int(bool(route)), process_order=seq or pid)


def demand(part, order=1):
    return dict(part_id=part, order_id=order)


def summaries(rows, steps, completed=(), started=(), covered=None, issued=None):
    return normal_part_progress_index(rows, steps, set(completed), STATUS_PROGRESS,
                                      set(started), covered or {}, issued or {})


class NormalSupplyProgressTests(unittest.TestCase):
    def test_completed_operation_not_delivery_or_issue(self):
        rows = [demand(1)]
        for status, expected in [('発注済',69), ('納入済',70), ('検査済',80),
                                 ('入庫済',85), ('出庫準備',90), ('出庫済',100)]:
            with self.subTest(status=status):
                steps = [step(1), step(2, state=status)]
                parts = summaries(rows, steps, (1,2), (1,2))
                self.assertEqual(parts[1].percent, expected)
                self.assertEqual(order_progress_index(rows, parts)[1], expected)
                self.assertEqual(selected_route_progress(steps, {1,2}, STATUS_PROGRESS,
                                                         {1,2})[1], parts[1])

    def test_unlinked_and_unstarted(self):
        rows = [demand(1), demand(2), demand(3)]
        parts = summaries(rows, [step(1), step(2,part=2,state='納入済')])
        self.assertEqual([parts[p].percent for p in (1,2,3)], [25,70,0])

    def test_only_final_stage_counts(self):
        parts = summaries([demand(1)], [step(1,state='出庫済'),step(2)], (1,2), (1,2))
        self.assertEqual(parts[1].percent,69)

    def test_additional_independent(self):
        steps = [step(1,state='出庫済'),step(2,route=7,state='未手配')]
        parts = summaries([demand(1)], steps, (1,), (1,))
        self.assertEqual(parts[1].percent,100)
        self.assertEqual(selected_route_progress(steps,{1},STATUS_PROGRESS,{1},selected_id=2)[1].percent,0)

    def test_bulk_only_issued_quantity_proves_complete(self):
        rows = [demand(1), demand(2)]
        covered = {1: {'demands':[{'part_id':1,'quantity':4}]}}
        steps = [step(1,state='出庫済'),step(2,part=2,state='納入済')]
        for issued in (0,1,3):
            parts = summaries(rows,steps,covered=covered,issued={1:issued})
            self.assertIsNone(parts[1].percent)
            self.assertIsNone(order_progress_index(rows,parts)[1])
        parts = summaries(rows,steps,covered=covered,issued={1:4})
        self.assertEqual(parts[1].percent,100)
        self.assertEqual(order_progress_index(rows,parts)[1],85)

    def test_order_deduplicates_parts_and_includes_unexpanded(self):
        rows = [demand(1),demand(1),demand(1),demand(2),demand(3,2),demand(None,3)]
        parts = summaries(rows,[step(1,state='出庫済'),step(2,part=3,state='納入済')])
        self.assertEqual(order_progress_index(rows,parts),{1:50,2:70,3:0})

    def test_no_false_100_by_rounding_or_ignoring_unknown(self):
        self.assertEqual(aggregate_progress([100]*100+[90]),99)
        self.assertEqual(aggregate_progress([100,100]),100)
        self.assertIsNone(aggregate_progress([100,None]))
        self.assertEqual(aggregate_progress([]),0)

    def test_gui_parent_aggregation_uses_shared_projection(self):
        tree = ast.parse((Path(__file__).resolve().parents[1]/'main.py').read_text(encoding='utf-8'))
        for name in ('DashboardWidget','ProgressTreeWidget'):
            cls = next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name==name)
            method = next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='refresh')
            source = ast.unparse(method)
            self.assertIn('normal_part_progress_index(',source)
            self.assertIn('order_progress_index(',source)
            self.assertNotIn('round(sum(info[\'progress\'])',source)


if __name__ == '__main__':
    unittest.main()
