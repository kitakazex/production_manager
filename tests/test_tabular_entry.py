import ast
import csv
import io
import unittest
from pathlib import Path
from unittest.mock import Mock
from tabular_entry import decode_cells, headed_cells, encode_cells


class EntryTests(unittest.TestCase):
    def test_excel_quoted_multiline_and_comma(self):
        text = '品番\t備考\nA-01\t"note, note\nnext line"'
        headers, rows = headed_cells(text)
        self.assertEqual(rows, [['A-01', 'note, note\nnext line']])
        self.assertEqual(headed_cells(encode_cells(headers, rows)), (headers, rows))

    def test_header_order_and_unknown_columns_preserved_for_mapping(self):
        headers, rows = headed_cells('品名\t品番\t進捗率\n試験品\tP-001\t100')
        self.assertEqual(headers, ['品名', '品番', '進捗率'])
        self.assertEqual(rows[0], ['試験品', 'P-001', '100'])

    def test_fixed_header_alias_and_reordering(self):
        result = headed_cells('発注先名称\t発注先コード\n加工会社\t001',
                              ['コード', '発注先・作業区名称', '備考'],
                              {'コード':['発注先コード'], '発注先・作業区名称':['発注先名称']})
        self.assertEqual(result[1], [['001', '加工会社', '']])

    def test_duplicate_and_reference_only_rejected(self):
        for text in ('品番\t品番\nA\tB',
                     '品番\t\nA\tB',
                     '参照専用（取込不可）\t品番\n1\tA',
                     '品番\t備考\nA',
                     'A\tＡ\n1\t2'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                headed_cells(text)

    def test_fixed_header_unrecognized_and_duplicate_alias_rejected(self):
        for text in ('コード\t無関係\n1\t2', 'コード\t発注先コード\n1\t2'):
            with self.assertRaises(ValueError):
                headed_cells(text, ['コード'], {'コード':['発注先コード']})

    def test_csv_and_excel_single_cell(self):
        self.assertEqual(headed_cells('品番,数量\n001,3'), (['品番','数量'], [['001','3']]))
        self.assertEqual(decode_cells('備考,補足', delimiter='\t'), [['備考,補足']])
        self.assertEqual(headed_cells('加工内容\n研磨,仕上げ')[1], [['研磨,仕上げ']])

    def test_blank_rows_and_leading_zeros(self):
        text = encode_cells(['品番','品名'], [['001',''], ['',''], ['002','試験品']])
        self.assertEqual(headed_cells(text)[1], [['001',''], ['002','試験品']])

    def test_shared_procurement_state_projection(self):
        import pandas as pd
        from progress_procurement_snapshot import procurement_import_frame
        h, rows = headed_cells('品番\t状態\t登録状態\t進捗率\n001\t出庫済\t手配済\t100')
        frame = procurement_import_frame(pd.DataFrame(rows, columns=h))
        self.assertEqual(list(frame.columns), ['品番','登録状態','進捗率'])
        self.assertEqual(frame.iloc[0]['登録状態'], '手配済')

    def test_holiday_same_validation_as_csv(self):
        from working_calendar_store import parse_holiday_csv
        h = ['国民の祝日・休日月日','国民の祝日・休日名称']
        headers, rows = headed_cells('国民の祝日・休日名称\t国民の祝日・休日月日\n元日\t2027/1/1', h)
        self.assertEqual(parse_holiday_csv(encode_cells(headers, rows, delimiter=',').encode()), {'2027-01-01':'元日'})

    def test_entry_source_routes_file_and_paste_without_reading_clipboard_on_cancel(self):
        tree = ast.parse((Path(__file__).resolve().parents[1] / 'main.py').read_text(encoding='utf-8-sig'))
        node = next(n for n in tree.body if getattr(n, 'name', None) == 'read_entry_source')
        dialog = Mock(return_value=None); parser = Mock(); file_parser = Mock()
        ns = dict(show_tabular_entry=dialog, read_master_clipboard=parser,
                  read_tabular_file=file_parser, QFileDialog=Mock(), APP_DIR='.')
        exec(compile(ast.Module(body=[node], type_ignores=[]), 'main.py', 'exec'), ns)
        read = ns['read_entry_source']
        self.assertIsNone(read(None, '生産計画', {'series':'機種'}, {}, (), paste=True))
        parser.assert_not_called(); ns['QFileDialog'].getOpenFileName.assert_not_called()
        dialog.return_value = '機種\nA'
        self.assertIs(read(None, '生産計画', {'series':'機種'}, {}, (), paste=True), parser.return_value)
        parser.assert_called_once_with('機種\nA')
        ns['QFileDialog'].getOpenFileName.return_value=('a.csv','')
        self.assertIs(read(None, '生産計画', {'series':'機種'}, {}, ()), file_parser.return_value)
        file_parser.assert_called_once_with('a.csv', {}, ())
