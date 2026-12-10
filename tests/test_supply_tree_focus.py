import unittest
from bulk_progress_view import filter_supply_focus


class SupplyTreeFocusTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            dict(part_id=101, order_id=1, part_no='A', procurement_id=12, is_additional=0),
            dict(part_id=101, order_id=1, part_no='A', procurement_id=13, is_additional=1),
            dict(part_id=102, order_id=2, part_no='A', procurement_id=14, is_additional=0),
            dict(part_id=103, order_id=1, part_no='B', procurement_id=None),
        ]
        self.bulk = [dict(id=101, number='BULK-000001'), dict(id=102, number='BULK-000002')]

    def test_exact_part_including_additional(self):
        rows, bulk = filter_supply_focus(self.rows, self.bulk, 101)
        self.assertEqual([r['procurement_id'] for r in rows], [12, 13])
        self.assertEqual(bulk, [])

    def test_bulk_key_does_not_match_part_id(self):
        rows, bulk = filter_supply_focus(self.rows, self.bulk, -101)
        self.assertEqual(rows, [])
        self.assertEqual(bulk, [self.bulk[0]])

    def test_part_without_steps(self):
        self.assertEqual(filter_supply_focus(self.rows, self.bulk, 103), ([self.rows[3]], []))

    def test_missing_or_invalid_key(self):
        for key in (0, 999, -999):
            with self.subTest(key=key):
                self.assertEqual(filter_supply_focus(self.rows, self.bulk, key), ([], []))
