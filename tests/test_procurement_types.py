import unittest
from procurement_types import (PROCUREMENT_TYPES, inspect_type, owner_kind,
                               manufacturing_process_enabled, validate_new_step)


class ProcurementTypesTests(unittest.TestCase):
    def test_exact_choices_and_owner(self):
        self.assertEqual(PROCUREMENT_TYPES, ('社内製作', '社外製作', '部品購入'))
        self.assertEqual([owner_kind(v) for v in PROCUREMENT_TYPES], ['社内', '社外', '社外'])

    def test_unset_is_not_a_fourth_type(self):
        for value in (None, '', '  '):
            self.assertEqual(inspect_type(value).state, 'unset')
            self.assertEqual(inspect_type(value).original, value)
            validate_new_step(value, '', allow_unset=True)
            with self.assertRaises(ValueError):
                owner_kind(value)

    def test_legacy_candidates_not_confirmed(self):
        for old, candidate in [('材料','部品購入'), ('購入品','部品購入'),
                               ('社内加工','社内製作'), ('外注加工','社外製作')]:
            result = inspect_type(old)
            self.assertEqual((result.state, result.original, result.candidate), ('legacy', old, candidate))
            with self.assertRaises(ValueError):
                validate_new_step(old, '切削')

    def test_ambiguous_legacy_not_guessed(self):
        for value in ('加工', '検査', '納品', '組立', '独自区分', ' 社内製作 '):
            result = inspect_type(value)
            self.assertEqual((result.state, result.original, result.candidate), ('legacy', value, None))

    def test_process_applicability(self):
        self.assertEqual([manufacturing_process_enabled(v) for v in PROCUREMENT_TYPES], [True, True, False])
        self.assertFalse(manufacturing_process_enabled(None))
        self.assertFalse(manufacturing_process_enabled('加工'))
        validate_new_step('部品購入', '')
        validate_new_step('社内製作', '切削')
        validate_new_step('社外製作', '熱処理')
        with self.assertRaises(ValueError):
            validate_new_step('部品購入', '切削')

    def test_canonical_and_invalid_input(self):
        for value in PROCUREMENT_TYPES:
            self.assertEqual(inspect_type(value).state, 'canonical')
        with self.assertRaises(ValueError):
            inspect_type(123)
        with self.assertRaises(ValueError):
            validate_new_step('社内製作', 123)
