import unittest
from issue_recovery import repair_steps
from work_order_sources import SourceKey


class IssueRecoveryTests(unittest.TestCase):
    def test_all_steps_and_exact_ids(self):
        source = {'steps': [dict(id=31, process_order=10, procurement_type='材料', processing_details='材料調達', vendor=''),
                            dict(id=47, process_order=20, procurement_type='', processing_details='', vendor='作業区A')]}
        rows = repair_steps(SourceKey('individual', 2), source)
        self.assertEqual([r[0] for r in rows], [31, 47])
        self.assertIn('変更候補：部品購入', rows[0][1])
        self.assertIn('担当未設定', rows[0][1])
        self.assertIn('手配区分未設定', rows[1][1])
        self.assertIn('製作工程未入力', rows[1][1])
        self.assertEqual(source['steps'][0]['procurement_type'], '材料')

    def test_additional_identity(self):
        source = {'steps': [dict(id=99, process_order=10, procurement_type='社外製作', processing_details='切削', vendor='A')]}
        self.assertEqual(repair_steps(SourceKey('individual_additional', 2, 7), source)[0][0], 99)

    def test_bulk_no_individual_id(self):
        for key in (SourceKey('bulk', 2), SourceKey('bulk_additional', 3)):
            rows = repair_steps(key, {'steps': [[10, '部品購入', '', 'A']]})
            self.assertIsNone(rows[0][0])
            self.assertNotIn('製作工程未入力', rows[0][1])
            self.assertNotIn('後続対応', rows[0][1])

    def test_missing_source(self):
        self.assertEqual(repair_steps(SourceKey('individual', 2), None), [])
