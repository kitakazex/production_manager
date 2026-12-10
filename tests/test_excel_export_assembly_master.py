import ast
from datetime import date, datetime
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any
import unittest

import pandas as pd
from openpyxl import load_workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo
from assembly_master_store import format_assembly_master_id
from test_db_fixture import make_test_db


class ExcelAssemblyMasterTest(unittest.TestCase):
    def setUp(self):
        tree = ast.parse((Path(__file__).resolve().parents[1] / 'main.py').read_text(encoding='utf-8-sig'))
        names = {'_read_sql_dataframe', '_progress_master', '_prepare_excel_frames', '_safe_table_name', '_style_export_workbook'}
        nodes = [n for n in tree.body if (isinstance(n, ast.FunctionDef) and n.name in names) or (isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'EXCEL_DATE_COLUMNS' for t in n.targets))]
        self.ns = dict(globals())
        exec(compile(ast.Module(body=nodes, type_ignores=[]), 'main.py', 'exec'), self.ns)
        self.conn = make_test_db()
        self.addCleanup(self.conn.close)
        self.conn.executescript('''CREATE TABLE vendor_masters(vendor_code TEXT, vendor_name TEXT, notes TEXT, owner_kind TEXT);
        CREATE TABLE choice_masters(category TEXT, value TEXT, sort_order INTEGER, progress_percent INTEGER);
        UPDATE assembly_process_masters SET collection_gap_days=0, issue_lead_days=2, assembly_gap_days=NULL WHERE id=1;''')

    def export(self, path):
        frames = self.ns['_prepare_excel_frames'](SimpleNamespace(conn=self.conn))
        with pd.ExcelWriter(path, engine='openpyxl') as writer:
            pd.DataFrame().to_excel(writer, sheet_name='サマリー', index=False)
            for name, frame in frames.items():
                frame.to_excel(writer, sheet_name=name, index=False)
            self.ns['_style_export_workbook'](writer, frames, datetime(2026, 12, 9))
        return load_workbook(path)

    def test_master_export(self):
        with TemporaryDirectory() as tmp:
            wb = self.export(Path(tmp) / 'snapshot.xlsx')
            try:
                ws = wb['組立工程マスタ']
                self.assertEqual(list(ws.values)[0], ('工程ID','機種','標準工程順','工程名','標準組立LT（日）','集結→出庫（日）','出庫LT（日）','出庫→組立（日）','備考'))
                self.assertEqual(list(ws.values)[1][:8], ('ID-001','TEST-MODEL',10,'Test assembly A',2,0,2,None))
                self.assertEqual(ws['A3'].value, 'ID-002')
                self.assertEqual(ws.freeze_panes, 'A2')
                self.assertIsNone(ws.auto_filter.ref)
                self.assertEqual(len(ws.tables), 1)
                row = next(c for c in wb['サマリー']['A'] if c.value == '組立工程マスタ')
                self.assertEqual(row.hyperlink.target, "#'組立工程マスタ'!A1")
                self.assertEqual(wb['サマリー'].cell(row.row, 2).value, '2 件')
            finally:
                wb.close()

    def test_empty_master_export(self):
        self.conn.execute('DELETE FROM assembly_plan_master_links')
        self.conn.execute('DELETE FROM assembly_process_masters')
        with TemporaryDirectory() as tmp:
            wb = self.export(Path(tmp) / 'snapshot.xlsx')
            try:
                ws = wb['組立工程マスタ']
                self.assertEqual(ws.max_row, 1)
                self.assertEqual(ws.max_column, 9)
                self.assertEqual(len(ws.tables), 0)
                self.assertEqual(ws.auto_filter.ref, 'A1:I1')
            finally:
                wb.close()
