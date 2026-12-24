import unittest
from procurement_step_edit import edit_choices, process_editable, edited_definition
from procurement_types import PROCUREMENT_TYPES


class ProcurementStepEditTests(unittest.TestCase):
    def test_new_choices(self):
        self.assertEqual([v for _, v in edit_choices()], ['', *PROCUREMENT_TYPES])

    def test_legacy_keep_option(self):
        self.assertEqual(edit_choices('材料')[-1][1], '材料')
        self.assertIn('変更候補：部品購入', edit_choices('材料')[-1][0])
        self.assertEqual(edited_definition('材料', ' 材料調達 ', '材料', ' 材料調達 '), ('材料', ' 材料調達 '))

    def test_unknown_legacy_is_not_guessed(self):
        self.assertEqual(edited_definition('独自区分', '検査', '独自区分', '検査'), ('独自区分', '検査'))
        with self.assertRaises(ValueError):
            edited_definition('独自区分', '検査')

    def test_explicit_conversion(self):
        self.assertEqual(edited_definition('社外製作', '切削', '加工', '切削'), ('社外製作', '切削'))
        self.assertEqual(edited_definition('部品購入', '材料調達', '材料', '材料調達'), ('部品購入', '材料調達'))

    def test_purchase_enabled(self):
        self.assertTrue(process_editable('部品購入'))
        self.assertTrue(process_editable('社内製作'))
        self.assertTrue(process_editable('社外製作'))
        self.assertEqual(edited_definition('部品購入', '購入・受入'), ('部品購入', '購入・受入'))

    def test_existing_purchase_content_editable(self):
        self.assertEqual(edited_definition('部品購入', '旧工程', '部品購入', '旧工程'), ('部品購入', '旧工程'))
        self.assertEqual(edited_definition('部品購入', '受入検査', '部品購入', '旧工程'), ('部品購入', '受入検査'))
        self.assertEqual(edited_definition('部品購入', '', '部品購入', '旧工程'), ('部品購入', ''))

    def test_unset_is_not_default_manufacturing(self):
        self.assertEqual(edited_definition('', ''), ('', ''))
        self.assertEqual(edited_definition('', '検査', '', '検査'), ('', '検査'))
