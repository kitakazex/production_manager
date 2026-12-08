import unittest
import test_bulk_procurement_edit as fixture
from bulk_progress_view import bulk_progress_view
from bulk_procurement_orders import cancel_bulk_order, preview_cancellation

class BulkProgressTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.EditTests('test_replace_and_preserve'); self.f.setUp()
        self.addCleanup(self.f.doCleanups); self.c=self.f.c
    def test_active_projection_read_only(self):
        before=list(self.c.iterdump()); orders,covered=bulk_progress_view(self.c)
        self.assertEqual(len(orders),1); self.assertEqual(orders[0]['number'],'BULK-000001')
        self.assertEqual(orders[0]['quantity'],6); self.assertEqual(set(covered),{1,4})
        self.assertTrue(orders[0]['steps']); self.assertEqual(before,list(self.c.iterdump()))
    def test_edit_refresh(self):
        self.f.edit(self.f.pick(1,5)); orders,covered=bulk_progress_view(self.c)
        self.assertEqual(set(covered),{1,5}); self.assertEqual(orders[0]['quantity'],7)
    def test_cancel_releases(self):
        cancel_bulk_order(self.c,1,'取消',preview_cancellation(self.c,1))
        self.assertEqual(bulk_progress_view(self.c),([],{}))
    def test_no_fake_execution_fields(self):
        orders,_=bulk_progress_view(self.c)
        self.assertNotIn('status',orders[0]); self.assertNotIn('progress',orders[0])
        self.assertNotIn('allocated',orders[0]['demands'][0])
