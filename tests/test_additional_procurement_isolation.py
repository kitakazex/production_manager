import sqlite3
import unittest
from test_db_fixture import make_test_db
from additional_procurement import register_additional_procurement
from procurement_expansion import preview_expansion, apply_expansion
from procurement_schedule import (prepare_procurement_schedule, apply_procurement_schedule,
    preview_production_procurement, apply_production_procurement)
from procurement_conflicts import check_part_progress_for_removal, ProcurementConflict
from working_calendar_store import ensure_calendar_tables


class AdditionalIsolationTests(unittest.TestCase):
    def setUp(self):
        self.c = make_test_db(row_factory=sqlite3.Row)
        self.addCleanup(self.c.close)
        ensure_calendar_tables(self.c)
        self.route = register_additional_procurement(self.c, part_id=1, quantity=3,
            reason='部品紛失', proposer='起案者', approver='承認者', source_step_ids=[1])

    def extra(self):
        return [tuple(r) for r in self.c.execute('SELECT * FROM procurements WHERE is_additional=1 ORDER BY id')]

    def test_single_schedule(self):
        before = self.extra()
        expected = prepare_procurement_schedule(self.c, 1, 1)
        self.assertEqual(len(expected[1]), 1)
        self.assertEqual(apply_procurement_schedule(self.c, 1, 1, expected), 1)
        self.assertEqual(before, self.extra())
        self.assertIsNotNone(self.c.execute('SELECT due_date FROM procurements WHERE id=1').fetchone()[0])

    def test_batch_schedule(self):
        before = self.extra()
        rows = preview_production_procurement(self.c, '2001')
        item = next(r for r in rows if r['part_id'] == 1)
        self.assertEqual(item['status'], '計算成功')
        self.assertEqual(apply_production_procurement(self.c, [item]), (1, 1))
        self.assertEqual(before, self.extra())

    def test_force_expansion(self):
        before = self.extra()
        rows = preview_expansion(self.c, None, force=True, part_id=1)
        self.assertEqual(rows[0]['action'], 'force')
        self.assertEqual(apply_expansion(self.c, rows), (1, 1, 1))
        self.assertEqual(before, self.extra())

    def test_missing_normal_step(self):
        self.c.execute('DELETE FROM procurements WHERE id=1')
        self.c.commit()
        before = self.extra()
        rows = preview_expansion(self.c, None, part_id=1)
        self.assertEqual(rows[0]['action'], 'add')
        apply_expansion(self.c, rows)
        self.assertEqual(before, self.extra())
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM procurements WHERE part_id=1 AND is_additional=0').fetchone()[0],1)

    def test_parent_removal_blocked(self):
        with self.assertRaises(ProcurementConflict):
            check_part_progress_for_removal(self.c, 1)
        check_part_progress_for_removal(self.c, 1, normal_only=True)

    def test_additional_progress_does_not_block_normal_schedule(self):
        self.c.execute("UPDATE procurements SET status='発注済', actual_received_date='2026-12-09' WHERE is_additional=1")
        self.c.commit()
        before = self.extra()
        item = next(r for r in preview_production_procurement(self.c, '2001') if r['part_id']==1)
        self.assertEqual(item['status'], '計算成功')
        apply_production_procurement(self.c, [item])
        self.assertEqual(before, self.extra())
