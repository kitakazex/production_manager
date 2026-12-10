import unittest
from procurement_types import PROCUREMENT_TYPES
from progress_status import (OPERATION_STATUSES, PART_STATUS_CANDIDATES,
                             operation_statuses, validate_operation_status)


class ProgressStatusTests(unittest.TestCase):
    def test_exact_operation_vocabulary(self):
        self.assertEqual(tuple(OPERATION_STATUSES), PROCUREMENT_TYPES)
        self.assertEqual(operation_statuses('社内製作'), ('未手配', '手配済', '着手中', '完了'))
        self.assertEqual(operation_statuses('社外製作'), ('未手配', '発注済', '完了', '納品済'))
        self.assertEqual(operation_statuses('部品購入'), ('未手配', '発注済', '納品済'))

    def test_part_candidates(self):
        self.assertEqual(PART_STATUS_CANDIDATES, ('未手配', '手配済', '納品済', '検査中', '入庫済', '出庫準備', '出庫済'))

    def test_all_valid_choices(self):
        for kind in PROCUREMENT_TYPES:
            for status in operation_statuses(kind):
                with self.subTest(kind=kind, status=status):
                    self.assertIsNone(validate_operation_status(kind, status))

    def test_incompatible_choices(self):
        all_statuses = set(PART_STATUS_CANDIDATES).union(*OPERATION_STATUSES.values(), {'納入済', '未着手', 'トラブル・停止中', '', None})
        for kind in PROCUREMENT_TYPES:
            for status in all_statuses.difference(operation_statuses(kind)):
                with self.subTest(kind=kind, status=status):
                    with self.assertRaises(ValueError):
                        validate_operation_status(kind, status)

    def test_unconfirmed_type_not_guessed(self):
        for kind in (None, '', '材料', '外注加工', '社内加工', ' 社内製作 ', '独自区分'):
            with self.subTest(kind=kind):
                with self.assertRaises(ValueError):
                    operation_statuses(kind)

    def test_definitions_immutable(self):
        with self.assertRaises(TypeError):
            OPERATION_STATUSES['部品購入'] = ('完了',)
