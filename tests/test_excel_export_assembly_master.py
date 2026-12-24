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
        from bulk_procurement_orders import ensure_bulk_orders
        from work_orders import create_work_order_tables
        from work_order_operations import create_work_order_operation_tables
        from work_order_sources import ensure_work_order_sources
        from work_order_issue import ensure_issue_schema
        from work_order_quantities import create_work_order_quantity_tables
        from work_order_handoffs import create_work_order_handoff_tables
        from work_order_deliveries import create_work_order_delivery_tables
        from bulk_allocation import ensure_allocation_schema
        from bulk_issue import ensure_bulk_issue_schema
        from assembly_supply_actuals import ensure_assembly_supply_actuals
        from assembly_completion import ensure_completion_history
        for ensure in (ensure_bulk_orders,create_work_order_tables,create_work_order_operation_tables,
                       ensure_work_order_sources,ensure_issue_schema,create_work_order_quantity_tables,
                       create_work_order_handoff_tables,create_work_order_delivery_tables,ensure_allocation_schema,
                       ensure_bulk_issue_schema,ensure_assembly_supply_actuals,ensure_completion_history):
            ensure(self.conn)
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
                self.assertEqual(list(ws.values)[0], ('工程ID','機種','標準工程順','工程名','組立区分','供給先Assy','標準組立LT（日）','集結→出庫（日）','出庫LT（日）','出庫→組立（日）','備考'))
                self.assertEqual(list(ws.values)[1][:10], ('ID-001','TEST-MODEL',10,'Test assembly A','未設定','—',2,0,2,None))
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
                self.assertEqual(ws.max_column, 11)
                self.assertEqual(len(ws.tables), 0)
                self.assertEqual(ws.auto_filter.ref, 'A1:K1')
            finally:
                wb.close()

    def test_supply_export_import_roundtrip(self):
        from assembly_master_import import read_import_file, register_rows
        from assembly_master_store import ensure_assembly_master_tables
        self.conn.execute("UPDATE assembly_process_masters SET assembly_kind='Assy' WHERE id=2")
        self.conn.execute("UPDATE assembly_process_masters SET assembly_kind='Sub Assy', supply_to_master_id=2 WHERE id=1")
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'snapshot.xlsx'
            wb = self.export(path)
            self.assertEqual(wb['組立工程マスタ']['F2'].value, 'ID-002 / Test assembly B')
            self.assertIn('人物マスタ', wb.sheetnames)
            wb.close()
            with sqlite3.connect(':memory:') as target:
                ensure_assembly_master_tables(target)
                ids = register_rows(target, read_import_file(path))
                self.assertEqual(target.execute('SELECT assembly_kind,supply_to_master_id FROM assembly_process_masters WHERE id=?',(ids[0],)).fetchone(), ('Sub Assy',ids[1]))

    def test_item_master_sheet_and_route_reference(self):
        from item_master import save_item, read_item_file
        self.conn.commit()
        save_item(self.conn,'TEST-PART','主軸','S45C')
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'snapshot.xlsx'
            wb=self.export(path)
            self.assertEqual(list(wb['品目マスタ'].values),[('品番','品名','材質'),('TEST-PART','主軸','S45C')])
            self.assertEqual(list(wb['加工工程マスタ'].values)[1][:3],('TEST-PART','主軸','S45C'))
            wb.close()
            self.assertEqual(read_item_file(path),[('TEST-PART','主軸','S45C')])

    def test_all_master_column_names(self):
        frames = self.ns['_prepare_excel_frames'](SimpleNamespace(conn=self.conn))
        expected = {
            '品目マスタ': ('品番','品名','材質'),
            '加工工程マスタ': ('品番','品名','材質','工程マスタ名','工程数','工程順','手配区分','加工内容','標準発注先・作業区','標準LT（日）','工程備考','マスタ備考'),
            '組立工程マスタ': ('工程ID','機種','標準工程順','工程名','組立区分','供給先Assy','標準組立LT（日）','集結→出庫（日）','出庫LT（日）','出庫→組立（日）','備考'),
            '発注先マスタ': ('コード','発注先・作業区名称','備考','担当区分'),
            '加工内容マスタ': ('加工内容','表示順'),
            '手配区分マスタ': ('手配区分','表示順'),
            'ステータスマスタ': ('ステータス','表示順','進捗率'),
            '人物マスタ': ('人物','表示順'),
        }
        for sheet, headers in expected.items():
            with self.subTest(sheet=sheet):
                self.assertEqual(tuple(frames[sheet].columns),headers)

    def test_business_headers_and_additional_quantity(self):
        self.conn.execute("""INSERT INTO procurements(part_id,process_order,created_at,updated_at,is_additional,route_id,additional_quantity,reason,proposer,approver) VALUES(1,10,'t','t',1,1,7,'補充','A','B')""")
        frames=self.ns['_prepare_excel_frames'](SimpleNamespace(conn=self.conn))
        self.assertTrue({'機種','製番','組立工程ID','組立工程名','部品集結日','部品出庫開始日','部品出庫完了日','組立開始日','組立完了予定日'} <= set(frames['生産計画'].columns))
        self.assertEqual(frames['生産計画'].iloc[0]['組立工程名'],'Test assembly A')
        self.assertTrue({'製番','組立工程ID','品番','品名','数量','図番','材質','手配工程数','完了工程数','備考'} <= set(frames['部品表'].columns))
        self.assertTrue({'手配種別','経路ID','手配個数','発注先・作業区','計画納期','状態','進捗率','判定','回答差(日)'} <= set(frames['手配'].columns))
        extra=frames['手配'].query("手配種別 == '追加'").iloc[0]
        self.assertEqual((extra['手配個数'],extra['経路ID']),(7,1))
        normal=frames['手配'].query("手配種別 == '通常'").iloc[0]
        self.assertEqual(normal['手配個数'],2)

    def test_empty_procurement_has_same_headers(self):
        self.conn.execute('DELETE FROM procurements')
        frame=self.ns['_prepare_excel_frames'](SimpleNamespace(conn=self.conn))['手配']
        self.assertTrue(frame.empty)
        self.assertTrue({'進捗率','判定','回答差(日)'} <= set(frame.columns))

    def test_calendar_export_preserves_configuration(self):
        from working_calendar_store import ensure_calendar_tables, import_holidays, set_period
        ensure_calendar_tables(self.conn)
        import_holidays(self.conn,{'2026-12-20':'検証祝日'})
        set_period(self.conn,date(2026,12,20),date(2026,12,20),True,'検証出勤')
        frames=self.ns['_prepare_excel_frames'](SimpleNamespace(conn=self.conn))
        self.assertEqual(len(frames['標準稼働曜日']),7)
        self.assertEqual(list(frames['祝日'].itertuples(index=False,name=None)),[('2026-12-20','検証祝日')])
        self.assertEqual(list(frames['個別稼働日設定'].itertuples(index=False,name=None)),[('2026-12-20','稼働日','検証出勤')])
        self.assertEqual(self.conn.execute('SELECT count(*) FROM working_calendar_overrides').fetchone()[0],1)


    def test_actual_progress_and_logistics_export(self):
        self.conn.executescript("""
        UPDATE procurements SET procurement_type='社内製作',status='発注済' WHERE id=1;
        INSERT INTO mes_work_orders(id,work_order_no,part_no,planned_quantity,created_at)
            VALUES(1,'WO-TEST','TEST-PART',2,'now');
        INSERT INTO mes_work_order_operations(id,work_order_id,process_order,process_name,owner_kind,owner_name,work_state,completed_on)
            VALUES(1,1,10,'加工','社内','A','完了','2026-12-14');
        INSERT INTO mes_work_order_sources(work_order_id,kind,part_id,snapshot_json) VALUES(1,'individual',1,'{}');
        INSERT INTO mes_work_order_operation_sources VALUES(1,1,10);
        INSERT INTO mes_work_order_quantity_records(operation_id,recorded_on,processed_qty,good_qty,defective_qty,created_at)
            VALUES(1,'2026-12-14',2,1,1,'now');
        INSERT INTO mes_work_order_deliveries(work_order_id,delivered_on,delivered_qty,created_at)
            VALUES(1,'2026-12-14',1,'now');
        """)
        before=self.conn.total_changes
        frames=self.ns['_prepare_excel_frames'](SimpleNamespace(conn=self.conn))
        r=frames['手配'].query("品番 == 'TEST-PART'").iloc[0]
        self.assertEqual((r['登録状態'],r['状態'],r['進捗率'],r['手配進捗率']),('発注済','完了',100,69))
        self.assertEqual((r['良品数量'],r['不良数量'],r['納品累計'],r['未納数量']),('1 個','1 個','1 個','1 個'))
        self.assertIn('工程良品不足 1個',r['判定'])
        self.assertIn('不良発生 1個',r['判定'])
        self.assertIn('TEST-PART',set(frames['要対応一覧']['品番']))
        self.assertIn('69%',frames['部品表'].query("品番 == 'TEST-PART'").iloc[0]['手配進捗／状態'])
        self.assertEqual(frames['手配'].query("品番 == 'TEST-PART-B'").iloc[0]['良品数量'],'未連携')
        self.assertEqual(self.conn.total_changes,before)
        for status,percent in [('納入済',70),('検査済',80),('入庫済',85),('出庫準備',90),('出庫済',100)]:
            self.conn.execute("UPDATE procurements SET status=? WHERE id=1",(status,))
            r=self.ns['_prepare_excel_frames'](SimpleNamespace(conn=self.conn))['手配'].query("品番 == 'TEST-PART'").iloc[0]
            self.assertEqual((r['状態'],r['手配進捗率']),(status,percent))
        with TemporaryDirectory() as tmp:
            wb=self.export(Path(tmp)/'snapshot.xlsx')
            try:
                ws=wb['手配']
                headers={cell.value:cell.column for cell in ws[1]}
                self.assertEqual(ws.cell(2,headers['手配進捗率']).number_format,'0"%"')
                self.assertEqual(len(wb['サマリー']._charts),1)
            finally:
                wb.close()

    def test_covered_demand_and_additional_are_separate(self):
        self.conn.executescript("""
        INSERT INTO bulk_procurement_orders(id,order_no,part_no,quantity,earliest_start,planned_start,planned_due,duration,minimum_quantity,route_json)
        VALUES(1,'BULK-TEST','TEST-PART',2,'2026-12-01','2026-12-01','2026-12-02',1,1,'[null,null,[]]');
        INSERT INTO bulk_procurement_demands VALUES(1,1,'2001','ID-001',2,'2026-12-02');
        INSERT INTO procurements(part_id,process_order,created_at,updated_at,is_additional,route_id,additional_quantity,reason,proposer,approver)
            VALUES(1,10,'t','t',1,1,7,'補充','A','B');
        """)
        frames=self.ns['_prepare_excel_frames'](SimpleNamespace(conn=self.conn))
        rows=frames['手配'].query("品番 == 'TEST-PART'")
        r=rows.query("手配種別 == 'まとめ手配参照'").iloc[0]
        self.assertEqual((r['状態'],r['供給元まとめ製番']),('まとめ手配参照','BULK-TEST'))
        self.assertTrue(pd.isna(r['進捗率']))
        self.assertTrue(pd.isna(r['手配進捗率']))
        extra=rows.query("手配種別 == '追加'").iloc[0]
        self.assertEqual((extra['手配進捗率'],extra['手配個数'],extra['供給元まとめ製番']),(0,7,''))
        self.assertNotIn('まとめ手配参照',set(frames['要対応一覧']['手配種別']))

    def test_display_status_is_not_reimported(self):
        from progress_procurement_snapshot import procurement_import_frame
        frame=pd.DataFrame([{'登録状態':'発注済','状態':'完了','進捗率':100,'手配進捗率':69}])
        result=procurement_import_frame(frame)
        self.assertEqual(list(result.columns),['登録状態','進捗率','手配進捗率'])
        self.assertEqual(result.iloc[0]['登録状態'],'発注済')
        self.assertIn('状態',frame.columns)
        legacy=pd.DataFrame([{'状態':'発注済'}])
        self.assertEqual(procurement_import_frame(legacy).iloc[0]['状態'],'発注済')

    def test_execution_sheets_in_shared_workbook(self):
        self.conn.executescript("""
        UPDATE assembly_process_masters SET assembly_kind='Assy' WHERE id=2;
        UPDATE assembly_process_masters SET assembly_kind='Sub Assy',supply_to_master_id=2 WHERE id=1;
        INSERT INTO bulk_procurement_orders(id,order_no,part_no,quantity,earliest_start,planned_start,planned_due,duration,minimum_quantity,route_json)
        VALUES(1,'BULK-TEST','TEST-PART',2,'2026-12-01','2026-12-01','2026-12-02',1,1,'[null,null,[]]');
        INSERT INTO bulk_procurement_demands VALUES(1,1,'2001','ID-001',2,'2026-12-02');
        """)
        before=list(self.conn.iterdump())
        with TemporaryDirectory() as tmp:
            wb=self.export(Path(tmp)/'snapshot.xlsx')
            try:
                sheets=('まとめ手配','まとめ手配製作指示','まとめ手配要求元','引当履歴','出庫履歴','組立実績','組立供給品確認','組立見なし履歴')
                for sheet in sheets:
                    ws=wb[sheet]
                    self.assertIn('参照専用（取込不可）',[c.value for c in ws[1]])
                    self.assertEqual(ws.freeze_panes,'A2')
                    self.assertTrue(any(c.value==sheet and c.hyperlink for c in wb['サマリー']['A']))
                values=list(wb['まとめ手配'].values)
                self.assertEqual(values[1][0:4],('BULK-TEST','通常',None,'TEST-PART'))
                self.assertEqual(wb['まとめ手配製作指示'].max_row,1)
                rows=list(wb['組立実績'].values)
                self.assertEqual(rows[1][0:6],('2001',10,'TEST-MODEL','ID-001','Test assembly A','Sub Assy'))
                self.assertEqual(rows[1][13],'納入前')
            finally:
                wb.close()
        self.assertEqual(before,list(self.conn.iterdump()))
