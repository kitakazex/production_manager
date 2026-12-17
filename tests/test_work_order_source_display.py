import unittest
import test_work_order_sources as fixture
from work_order_source_display import source_production_labels
from work_order_sources import SourceKey
from work_orders import register_work_order


class SourceDisplayTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.SourceTests('test_four_types')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.c = self.f.c

    def test_individual_and_split(self):
        a = self.f.issue(SourceKey('individual', 2), 'A')
        b = self.f.issue(SourceKey('individual', 2), 'B')
        expected = self.c.execute('SELECT o.production_no FROM parts p JOIN production_orders o ON o.id=p.production_order_id WHERE p.id=2').fetchone()[0]
        self.assertEqual(source_production_labels(self.c), {a: expected, b: expected})

    def test_additional(self):
        route = self.f.add_ind()
        oid = self.f.issue(SourceKey('individual_additional', 1, route))
        expected = self.c.execute('SELECT o.production_no FROM parts p JOIN production_orders o ON o.id=p.production_order_id WHERE p.id=1').fetchone()[0]
        self.assertEqual(source_production_labels(self.c)[oid], expected)

    def test_bulk_and_additional(self):
        aid = self.f.add_bulk()
        a = self.f.issue(SourceKey('bulk', 1), 'A')
        b = self.f.issue(SourceKey('bulk_additional', aid), 'B')
        number = self.c.execute('SELECT order_no FROM bulk_procurement_orders WHERE id=1').fetchone()[0]
        refs = [r[0] for r in self.c.execute('SELECT DISTINCT production_no FROM bulk_procurement_demands WHERE bulk_order_id=1 ORDER BY production_no')]
        expected = f'{number}（要求元：'+('、'.join(refs) or 'なし')+'）'
        self.assertEqual(source_production_labels(self.c), {a: expected, b: expected})

    def test_standalone_and_read_only(self):
        oid = register_work_order(self.c, 'standalone', 'TEST-PART', 1)
        before = self.c.total_changes
        self.assertEqual(source_production_labels(self.c)[oid], '手配元未接続')
        self.assertEqual(self.c.total_changes, before)
