"""Reference history must not alter plan eligibility or execution facts."""
import unittest
import test_bulk_procurement_edit as edit_tests
from bulk_procurement_orders import (released_requirement_history, release_history_text,
    cancel_bulk_order, preview_cancellation, preview_registration, register_bulk_order)
from bulk_procurement_candidates import unavailable_requirements


class ReleaseHistoryTests(unittest.TestCase):
    def setUp(self):
        fixture = edit_tests.EditTests('test_replace_and_preserve')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.f = fixture
        self.c = fixture.c

    def key(self, pid):
        r = self.f.rows[pid]
        return (r[0],r[2],r[4],r[5])

    def history(self, *ids):
        return released_requirement_history(self.c, [self.key(i) for i in ids])

    def test_no_history_for_active_plan(self):
        self.assertEqual(self.history(1,4,5), {})

    def test_cancellation_reference_only(self):
        cancel_bulk_order(self.c,1,'再編成',preview_cancellation(self.c,1))
        before = list(self.c.iterdump())
        result = self.history(1,4,5)
        self.assertEqual(set(result), {self.key(1),self.key(4)})
        self.assertEqual(result[self.key(4)][0][1:], ('BULK-000001','計画取消',4,'再編成'))
        self.assertIn('再編成',release_history_text(result[self.key(4)]))
        self.assertEqual(before,list(self.c.iterdump()))
        self.assertNotIn(4, unavailable_requirements(self.c))
        rows=self.f.pick(4,5); p=preview_registration(self.c,rows,self.f.day,3)
        self.assertEqual(register_bulk_order(self.c,rows,self.f.day,3,'',p),'BULK-000002')

    def test_edit_only_removed_and_then_cancel(self):
        self.f.edit(self.f.pick(1,5))
        result=self.history(1,4,5)
        self.assertEqual(set(result),{self.key(4)})
        self.assertEqual(result[self.key(4)][0][2],'構成除外')
        cancel_bulk_order(self.c,1,'取消',preview_cancellation(self.c,1))
        result=self.history(1,4,5)
        self.assertEqual(result[self.key(4)][0][2],'構成除外')
        self.assertEqual(result[self.key(5)][0][2],'計画取消')

    def test_same_part_different_identity_not_matched(self):
        cancel_bulk_order(self.c,1,'取消',preview_cancellation(self.c,1))
        pid,prod,assembly,part=self.key(1)
        self.assertEqual(released_requirement_history(self.c,[(pid,'別製番',assembly,part),(999,prod,assembly,part),(pid,prod,assembly,'別品番')]),{})

    def test_multiple_releases(self):
        self.f.edit(self.f.pick(1,5)); self.f.edit(self.f.pick(1,4)); self.f.edit(self.f.pick(1,5))
        self.assertEqual(len(self.history(4)[self.key(4)]),2)
