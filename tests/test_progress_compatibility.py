import unittest
from dataclasses import FrozenInstanceError

from progress_compatibility import LEGACY_STATUSES, inspect_legacy_status
from progress_status import validate_operation_status


class ProgressCompatibilityTests(unittest.TestCase):
    def test_legacy_vocabulary(self):
        self.assertEqual(LEGACY_STATUSES, ('未手配', '発注済', '納入済', '入庫済', '出庫済'))

    def test_all_fifteen_pairs(self):
        expected = {
            '社内製作': ('未手配', '手配済', None, None, None),
            '社外製作': ('未手配', '発注済', '納品済', None, None),
            '部品購入': ('未手配', '発注済', '納品済', None, None),
        }
        for kind, candidates in expected.items():
            for original, candidate in zip(LEGACY_STATUSES, candidates):
                with self.subTest(kind=kind, original=original):
                    result = inspect_legacy_status(kind, original)
                    self.assertEqual(result.original_status, original)
                    self.assertEqual(result.status_kind, 'legacy')
                    self.assertEqual(result.procurement_type.original, kind)
                    self.assertEqual(result.candidate, candidate)
                    self.assertEqual(result.reasons, ('business_evidence_required',) if candidate else ('legacy_meaning_requires_review',))
                    if candidate:
                        validate_operation_status(kind, candidate)

    def test_unconfirmed_types_never_used(self):
        for kind in (None, '', '材料', '外注加工', '社内加工', '購入品', '加工', ' 社内製作 ', '独自区分'):
            for status in LEGACY_STATUSES:
                with self.subTest(kind=kind, status=status):
                    result = inspect_legacy_status(kind, status)
                    self.assertIsNone(result.candidate)
                    self.assertEqual(result.procurement_type.original, kind)
                    self.assertIn('procurement_type_unconfirmed', result.reasons)

    def test_missing_status_preserved(self):
        for status in (None, '', '  '):
            result = inspect_legacy_status('社内製作', status)
            self.assertEqual(result.original_status, status)
            self.assertEqual(result.status_kind, 'unset')
            self.assertIsNone(result.candidate)
            self.assertEqual(result.reasons, ('status_unset',))

    def test_unknown_status_not_normalized(self):
        for status in ('独自状態', ' 未手配 ', '手配済', '着手中', '完了', '納品済'):
            result = inspect_legacy_status('社内製作', status)
            self.assertEqual(result.original_status, status)
            self.assertEqual(result.status_kind, 'unknown')
            self.assertIsNone(result.candidate)
            self.assertEqual(result.reasons, ('status_unknown',))

    def test_both_issues_reported(self):
        result = inspect_legacy_status('材料', '不明')
        self.assertEqual(result.reasons, ('procurement_type_unconfirmed', 'status_unknown'))
        self.assertEqual(result.procurement_type.candidate, '部品購入')
        self.assertIsNone(result.candidate)

    def test_invalid_input_rejected(self):
        for kind, status in ((123, '未手配'), ('社内製作', 123)):
            with self.assertRaises(ValueError):
                inspect_legacy_status(kind, status)

    def test_result_immutable_and_not_confirmed(self):
        result = inspect_legacy_status('社内製作', '未手配')
        self.assertFalse(hasattr(result, 'confirmed_status'))
        with self.assertRaises(FrozenInstanceError):
            result.candidate = '完了'
