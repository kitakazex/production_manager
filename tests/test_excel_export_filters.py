import ast
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile
from xml.etree import ElementTree as ET

import pandas as pd
from openpyxl.chart import BarChart, Reference
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo


class ExcelExportFiltersTest(unittest.TestCase):
    def test_export_filter_ownership(self):
        # GUIを起動せず、本番の出力書式関数を実行する。
        tree = ast.parse((Path(__file__).resolve().parents[1] / 'main.py').read_text(encoding='utf-8-sig'))
        nodes = [n for n in tree.body if (isinstance(n, ast.FunctionDef) and n.name in {'_safe_table_name', '_style_export_workbook'}) or (isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'EXCEL_DATE_COLUMNS' for t in n.targets))]
        ns = dict(globals())
        exec(compile(ast.Module(body=nodes, type_ignores=[]), 'main.py', 'exec'), ns)
        frames = {'生産計画': pd.DataFrame({'製番': ['A']}), '部品表': pd.DataFrame({'品番': []}), '手配': pd.DataFrame({'ステータス': ['未手配'], '納期判定': ['未手配']}), '要対応一覧': pd.DataFrame({'品番': ['P']})}
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'snapshot.xlsx'
            with pd.ExcelWriter(path, engine='openpyxl') as writer:
                pd.DataFrame().to_excel(writer, sheet_name='サマリー', index=False)
                for name, frame in frames.items():
                    frame.to_excel(writer, sheet_name=name, index=False)
                ns['_style_export_workbook'](writer, frames, datetime(2026, 12, 9))
            tag = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
            with ZipFile(path) as z:
                self.assertIsNone(z.testzip())
                for i in (2, 4, 5):
                    sheet = ET.fromstring(z.read(f'xl/worksheets/sheet{i}.xml'))
                    self.assertIsNone(sheet.find(tag + 'autoFilter'))
                    self.assertIsNotNone(sheet.find(tag + 'tableParts'))
                empty = ET.fromstring(z.read('xl/worksheets/sheet3.xml'))
                self.assertIsNotNone(empty.find(tag + 'autoFilter'))
                self.assertIsNone(empty.find(tag + 'tableParts'))
                tables = [n for n in z.namelist() if n.startswith('xl/tables/') and n.endswith('.xml')]
                self.assertEqual(len(tables), 3)
                for name in tables:
                    table = ET.fromstring(z.read(name))
                    self.assertEqual(table.find(tag + 'autoFilter').get('ref'), table.get('ref'))
                self.assertIn('xl/charts/chart1.xml', z.namelist())
