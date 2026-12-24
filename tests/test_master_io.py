import ast
import csv
import io
import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Any
import unittest
from unittest.mock import Mock
import pandas as pd
from test_db_fixture import make_test_db


class MasterIOTests(unittest.TestCase):
    def setUp(self):
        tree = ast.parse((Path(__file__).resolve().parents[1]/'main.py').read_text(encoding='utf-8-sig'))
        names = {'normalize_header','read_tabular_file','read_master_clipboard','ImportData',
                 'ROUTE_MASTER_HEADER_ALIASES','VENDOR_MASTER_HEADER_ALIASES','ORDER_HEADER_ALIASES','BOM_HEADER_ALIASES','PROCUREMENT_HEADER_ALIASES','confirm_processing_picker'}
        nodes = [n for n in tree.body if getattr(n,'name',None) in names or
                 isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id in names for t in n.targets)]
        nodes.extend(n for node in tree.body if isinstance(node,ast.ClassDef) and node.name=='Database' for n in node.body if getattr(n,'name',None) in {'upsert_route_master_rows','upsert_vendor_rows','save_choice_master'})
        nodes.append(next(n for node in tree.body if isinstance(node,ast.ClassDef) and node.name=='CommonMastersWidget' for n in node.body if getattr(n,'name',None)=='paste_choices'))
        nodes.append(next(n for node in tree.body if isinstance(node,ast.ClassDef) and node.name=='CommonMastersWidget' for n in node.body if getattr(n,'name',None)=='paste_vendors'))
        nodes.append(next(n for node in tree.body if isinstance(node,ast.ClassDef) and node.name=='MastersWidget' for n in node.body if getattr(n,'name',None)=='paste_master'))
        self.ns = dict(globals())
        exec(compile(ast.Module(body=nodes,type_ignores=[]),'main.py','exec'),self.ns)
        self.conn = make_test_db(row_factory=sqlite3.Row)
        self.addCleanup(self.conn.close)
        self.conn.execute("CREATE TABLE import_history(imported_at,source_file,row_count,notes)")
        self.conn.commit()
        from item_master import save_item
        save_item(self.conn,'M-1','試験品','SS400')

    def map_route(self, data):
        norm = self.ns['normalize_header']
        aliases = self.ns['ROUTE_MASTER_HEADER_ALIASES']
        mapping = {norm(a):k for k,al in aliases.items() for a in al}
        return [{mapping[norm(c)]:None if pd.isna(v) else v for c,v in row.items() if norm(c) in mapping}
                for row in data.frame.to_dict('records')]

    def test_shared_workbook_and_clipboard_master_columns(self):
        columns = ['品番','工程マスタ名','工程順','手配区分','加工内容','標準発注先','標準リードタイム日数','工程備考','マスタ備考']
        data = ['M-1','標準',10,'社内製作','旋盤','旋盤区',4,'工程の備考','マスタの備考']
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'share.xlsx'
            with pd.ExcelWriter(path,engine='openpyxl') as writer:
                pd.DataFrame({'サマリー':['参照']}).to_excel(writer,sheet_name='サマリー',index=False)
                pd.DataFrame([data],columns=columns).to_excel(writer,sheet_name='加工工程マスタ',index=False)
            source = self.ns['read_tabular_file'](str(path),self.ns['ROUTE_MASTER_HEADER_ALIASES'],('加工工程マスタ','品番工程マスタ'))
            rows = self.map_route(source)
            db=SimpleNamespace(conn=self.conn)
            self.assertEqual(self.ns['upsert_route_master_rows'](db,rows,str(path)),(1,[]))
            self.assertEqual(tuple(self.conn.execute("SELECT s.lead_time_days,s.notes,m.notes FROM route_master_steps s JOIN route_masters m ON s.route_master_id=m.id WHERE m.part_no='M-1'").fetchone()),(4,'工程の備考','マスタの備考'))
            clipboard='\t'.join(columns)+'\n'+'\t'.join(map(str,data))
            result=self.ns['read_master_clipboard'](clipboard)
            self.assertEqual(self.map_route(result)[0]['lead_time_days'],'4')
            self.assertEqual(self.ns['upsert_route_master_rows'](db,self.map_route(result),'clipboard',skip_existing=False),(1,[]))

    def setup_paste_dialog(self):
        dialog, editor, buttons, warning, clipboard = (Mock() for _ in range(5))
        box_factory = Mock(return_value=buttons)
        box_factory.Ok, box_factory.Cancel = 1, 2
        self.ns.update(QDialog=Mock(return_value=dialog),
                       QVBoxLayout=Mock(), QLabel=Mock(),
                       TabularEntryEditor=Mock(return_value=editor),
                       QCheckBox=Mock(return_value=SimpleNamespace(isChecked=lambda:False)),
                       QDialogButtonBox=box_factory,
                       QMessageBox=SimpleNamespace(warning=warning),
                       QApplication=SimpleNamespace(clipboard=clipboard))
        widget = SimpleNamespace(_import_route_data=Mock())
        return dialog, editor, buttons, warning, clipboard, widget

    def test_route_paste_open_cancel_does_not_validate_clipboard(self):
        dialog, editor, buttons, warning, clipboard, widget = self.setup_paste_dialog()
        dialog.exec.return_value = 0
        self.ns['paste_master'](widget)
        dialog.exec.assert_called_once()
        editor.toPlainText.assert_not_called()
        clipboard.assert_not_called()
        warning.assert_not_called()
        widget._import_route_data.assert_not_called()

    def test_route_paste_invalid_then_valid_without_closing(self):
        dialog, editor, buttons, warning, clipboard, widget = self.setup_paste_dialog()
        def interact():
            confirm = buttons.accepted.connect.call_args.args[0]
            editor.toPlainText.return_value = ''
            confirm()
            warning.assert_called_once()
            dialog.accept.assert_not_called()
            editor.toPlainText.return_value = '品番\t工程順\nM-1\t10'
            confirm()
            dialog.accept.assert_called_once()
            return 1
        dialog.exec.side_effect = interact
        self.ns['paste_master'](widget)
        clipboard.assert_not_called()
        widget._import_route_data.assert_called_once()
        data = widget._import_route_data.call_args.args[0]
        self.assertEqual(self.map_route(data), [{'part_no':'M-1','process_order':'10'}])

    def test_vendor_paste_open_cancel_does_not_read_clipboard_or_save(self):
        dialog, editor, buttons, warning, clipboard, widget = self.setup_paste_dialog()
        widget.db=SimpleNamespace(upsert_vendor_rows=Mock())
        widget.on_change=Mock()
        dialog.exec.return_value=0
        self.ns['paste_vendors'](widget)
        dialog.exec.assert_called_once()
        clipboard.assert_not_called()
        editor.toPlainText.assert_not_called()
        warning.assert_not_called()
        widget.db.upsert_vendor_rows.assert_not_called()
        widget.on_change.assert_not_called()

    def test_vendor_paste_retry_and_save_with_header(self):
        dialog, editor, buttons, warning, clipboard, widget = self.setup_paste_dialog()
        widget.db=SimpleNamespace(upsert_vendor_rows=Mock(return_value=(1,0,[])))
        widget.on_change=Mock()
        self.ns['QMessageBox'].information=Mock()
        def interact():
            confirm=buttons.accepted.connect.call_args.args[0]
            for invalid in ('', 'コード\t発注先・作業区名称\t備考\t担当区分', '001'):
                editor.toPlainText.return_value=invalid
                confirm()
                dialog.accept.assert_not_called()
                widget.db.upsert_vendor_rows.assert_not_called()
            editor.toPlainText.return_value='コード\t発注先・作業区名称\t備考\t担当区分\n001\t旋盤区\t備考\t社内'
            confirm()
            dialog.accept.assert_called_once()
            return 1
        dialog.exec.side_effect=interact
        self.ns['paste_vendors'](widget)
        self.assertEqual(warning.call_count,3)
        clipboard.assert_not_called()
        widget.db.upsert_vendor_rows.assert_called_once_with([dict(vendor_code='001',vendor_name='旋盤区',notes='備考',owner_kind='社内')],'clipboard',skip_existing=True,skipped=[])
        widget.on_change.assert_called_once()

    def test_vendor_paste_without_header_and_optional_columns(self):
        for source in ('002\t外注先', '002,外注先'):
            with self.subTest(source=source):
                dialog, editor, buttons, warning, clipboard, widget=self.setup_paste_dialog()
                widget.db=SimpleNamespace(upsert_vendor_rows=Mock(return_value=(1,0,[])))
                widget.on_change=Mock()
                self.ns['QMessageBox'].information=Mock()
                def interact():
                    editor.toPlainText.return_value=source
                    buttons.accepted.connect.call_args.args[0]()
                    return 1
                dialog.exec.side_effect=interact
                self.ns['paste_vendors'](widget)
                warning.assert_not_called()
                widget.db.upsert_vendor_rows.assert_called_once_with([dict(vendor_code='002',vendor_name='外注先',notes='',owner_kind='')],'clipboard',skip_existing=True,skipped=[])

    def test_malformed_clipboard_rejected(self):
        with self.assertRaises(ValueError):
            self.ns['read_master_clipboard']('品番\t工程順\nA\t10\t余分')

    def test_cp932_vendor_and_named_headers(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'vendor.csv'
            path.write_bytes('コード,発注先・作業区名称,備考,担当区分\n001,加工区,例,社内'.encode('cp932'))
            result=self.ns['read_tabular_file'](str(path),self.ns['VENDOR_MASTER_HEADER_ALIASES'],('発注先マスタ',))
            self.assertEqual(result.frame.iloc[0].tolist(),['001','加工区','例','社内'])

    def run_choice_paste(self,category,text,*,update=False,cancel=False):
        dialog,editor,buttons,warning,clipboard,widget=self.setup_paste_dialog()
        self.ns['QCheckBox']=Mock(return_value=SimpleNamespace(isChecked=lambda:update))
        self.ns['QMessageBox'].information=Mock()
        db=SimpleNamespace(conn=self.conn)
        db.save_choice_master=Mock(side_effect=lambda *args,**kw:self.ns['save_choice_master'](db,*args,**kw))
        widget.db=db; widget.on_change=Mock()
        widget.INFO={'processing_details':('加工内容',False),'procurement_type':('手配区分',False),'status':('ステータス',True),'person':('人物',False)}
        if cancel:
            dialog.exec.return_value=0
        else:
            def interact():
                confirm=buttons.accepted.connect.call_args.args[0]
                editor.toPlainText.return_value=''
                confirm()
                warning.assert_called_once()
                dialog.accept.assert_not_called()
                db.save_choice_master.assert_not_called()
                editor.toPlainText.return_value=text
                confirm()
                dialog.accept.assert_called_once()
                return 1
            dialog.exec.side_effect=interact
        self.ns['paste_choices'](widget,category)
        clipboard.assert_not_called()
        if cancel:
            editor.toPlainText.assert_not_called()
            db.save_choice_master.assert_not_called()
            widget.on_change.assert_not_called()
        return widget

    def test_choice_paste_all_categories_cancel_no_clipboard(self):
        for category in ('processing_details','procurement_type','status','person'):
            with self.subTest(category=category):
                self.run_choice_paste(category,'',cancel=True)

    def test_choice_paste_processing_headerless(self):
        self.setup_processing_master()
        self.run_choice_paste('processing_details','旋盤\t30\n研削\t40')
        self.run_choice_paste('processing_details','加工内容\n穴あけ')
        self.assertEqual([tuple(r) for r in self.conn.execute("SELECT value,sort_order FROM choice_masters ORDER BY sort_order")],[('穴あけ',10),('旋盤',30),('研削',40)])

    def test_purchase_content_display_preserves_source(self):
        from processing_master import display_processing_content,procurement_stage_label
        for kind in ('部品購入','社内製作','社外製作'):
            self.assertEqual(display_processing_content(kind,'市販品手配・受入検査'),'市販品手配・受入検査')
            self.assertEqual(procurement_stage_label(kind,'市販品手配・受入検査'),'市販品手配・受入検査')
        self.assertEqual(display_processing_content('部品購入',''),'')
        self.assertEqual(procurement_stage_label('部品購入',''),'部品購入')

    def test_purchase_processing_import_approval(self):
        from processing_master import route_processing_candidates
        self.setup_processing_master()
        db=SimpleNamespace(conn=self.conn)
        method=self.ns['upsert_route_master_rows']
        row=dict(part_no='M-1',route_name='標準',procurement_type='部品購入',process_order=10,processing_details='市販品手配')
        self.assertEqual(route_processing_candidates(self.conn,[row]),['市販品手配'])
        count,errors=method(db,[row],'test',approved_processing=set())
        self.assertEqual(count,0)
        self.assertEqual(len(errors),1)
        self.assertEqual(method(db,[row],'test',approved_processing={'市販品手配'}),(1,[]))
        self.assertEqual(self.conn.execute("SELECT processing_details FROM route_master_steps s JOIN route_masters m ON m.id=s.route_master_id WHERE m.part_no='M-1'").fetchone()[0],'市販品手配')
        self.assertEqual(self.conn.execute("SELECT value FROM choice_masters WHERE category='processing_details'").fetchone()[0],'市販品手配')

    def test_common_status_paste_preserves_fixed_percent(self):
        from common_progress_master import seed_standard_choices
        self.conn.execute("""CREATE TABLE choice_masters(id INTEGER PRIMARY KEY, category,value,sort_order,progress_percent,created_at,updated_at,UNIQUE(category,value))""")
        seed_standard_choices(self.conn,'now')
        self.run_choice_paste('status','ステータス\t表示順\t進捗率\n着手中\t42\t25～69（変動）\n検査済\t43\t80\n出庫済\t44\t99',update=True)
        result={r[0]:(r[1],r[2]) for r in self.conn.execute("SELECT value,sort_order,progress_percent FROM choice_masters WHERE category='status'")}
        self.assertEqual(result['着手中'],(42,None))
        self.assertEqual(result['検査済'],(43,80))
        self.assertEqual(result['出庫済'][1],100)
        self.assertNotEqual(result['出庫済'][0],44)

    def test_route_duplicate_preserves_existing_but_new_step_is_added(self):
        db=SimpleNamespace(conn=self.conn)
        method=self.ns['upsert_route_master_rows']
        row=dict(part_no='M-1',route_name='標準',process_order=10,processing_details='旧',master_notes='保持')
        self.assertEqual(method(db,[row],'test'),(1,[]))
        skips=[]
        self.assertEqual(method(db,[dict(row,processing_details='変更',master_notes='変更'),dict(row,process_order=20,processing_details='新規',master_notes='変更')],'test',skipped=skips),(1,[]))
        self.assertEqual(len(skips),1)
        self.assertEqual([tuple(r) for r in self.conn.execute("SELECT s.process_order,s.processing_details,m.notes FROM route_master_steps s JOIN route_masters m ON s.route_master_id=m.id WHERE m.part_no='M-1' ORDER BY s.process_order")],[(10,'旧','保持'),(20,'新規','保持')])
        self.assertEqual(method(db,[dict(row,processing_details='明示更新')],'test',skip_existing=False),(1,[]))
        self.assertEqual(self.conn.execute("SELECT processing_details FROM route_master_steps s JOIN route_masters m ON m.id=s.route_master_id WHERE m.part_no='M-1' AND process_order=10").fetchone()[0],'明示更新')

    def test_vendor_duplicate_by_code_or_name_skips_new_rows_continue(self):
        self.conn.execute("CREATE TABLE vendor_masters(id INTEGER PRIMARY KEY,vendor_code TEXT UNIQUE,vendor_name TEXT UNIQUE,notes TEXT,created_at TEXT,updated_at TEXT,owner_kind TEXT DEFAULT '')")
        db=SimpleNamespace(conn=self.conn)
        method=self.ns['upsert_vendor_rows']
        row=dict(vendor_code='001',vendor_name='旋盤',owner_kind='社内',notes='保持')
        self.assertEqual(method(db,[row],'test'),(1,0,[]))
        skipped=[]
        self.assertEqual(method(db,[dict(row,vendor_name='別名'),dict(row,vendor_code='002'),dict(row,vendor_code='003',vendor_name='外注',owner_kind='社外')],'test',skipped=skipped),(1,0,[]))
        self.assertEqual(len(skipped),2)
        self.assertEqual(tuple(self.conn.execute("SELECT vendor_name,notes,owner_kind FROM vendor_masters WHERE vendor_code='001'").fetchone()),('旋盤','保持','社内'))
        self.assertEqual(method(db,[dict(row,notes='明示更新')],'test',skip_existing=False),(0,1,[]))
        self.assertEqual(self.conn.execute("SELECT notes FROM vendor_masters WHERE vendor_code='001'").fetchone()[0],'明示更新')

    def test_common_choice_default_skip_continues(self):
        self.conn.execute("CREATE TABLE choice_masters(id INTEGER PRIMARY KEY, category,value,sort_order,progress_percent,created_at,updated_at,UNIQUE(category,value))")
        self.conn.execute("INSERT INTO choice_masters(category,value,sort_order) VALUES('person','既存',10)")
        self.conn.commit()
        self.run_choice_paste('person','人物\t表示順\n既存\t30\n新規\t40')
        self.assertEqual([tuple(r) for r in self.conn.execute("SELECT value,sort_order FROM choice_masters ORDER BY sort_order")],[('既存',10),('新規',40)])

    def setup_processing_master(self):
        self.conn.execute("CREATE TABLE choice_masters(id INTEGER PRIMARY KEY, category,value,sort_order,progress_percent,created_at,updated_at,UNIQUE(category,value))")
        self.conn.commit()

    def test_processing_preview_and_import_approval(self):
        from processing_master import route_processing_candidates,register_processing_name
        self.setup_processing_master()
        with self.conn:
            register_processing_name(self.conn,'旋盤')
        db=SimpleNamespace(conn=self.conn)
        method=self.ns['upsert_route_master_rows']
        row=dict(part_no='M-1',route_name='標準',procurement_type='社内製作',process_order=10,processing_details='旋盤')
        self.assertEqual(method(db,[row],'test',approved_processing=set()),(1,[]))
        rows=[dict(row,processing_details='重複のため不要'),
              dict(row,process_order=20,processing_details='研削'),
              dict(row,process_order=30,procurement_type='部品購入',processing_details=''),
              dict(row,process_order=40,processing_details='放電'),
              dict(row,part_no='未登録',processing_details='不要')]
        self.assertEqual(route_processing_candidates(self.conn,rows),['放電','研削'])
        skips=[]
        count,errors=method(db,rows,'test',approved_processing={'研削'},skipped=skips)
        self.assertEqual(count,2);self.assertEqual(len(errors),2);self.assertEqual(len(skips),1)
        self.assertEqual([r[0] for r in self.conn.execute("SELECT value FROM choice_masters ORDER BY value")],sorted(['旋盤','研削']))
        self.assertEqual([r[0] for r in self.conn.execute("SELECT process_order FROM route_master_steps s JOIN route_masters m ON m.id=s.route_master_id WHERE m.part_no='M-1' ORDER BY process_order")],[10,20,30])

    def test_unregistered_existing_legacy_name_can_remain(self):
        from processing_master import route_processing_candidates
        self.setup_processing_master()
        db=SimpleNamespace(conn=self.conn)
        method=self.ns['upsert_route_master_rows']
        row=dict(part_no='M-1',route_name='標準',procurement_type='社外製作',process_order=10,processing_details='既存加工')
        method(db,[row],'legacy')
        self.assertEqual(route_processing_candidates(self.conn,[row],skip_existing=False),[])
        self.assertEqual(method(db,[row],'test',skip_existing=False,approved_processing=set()),(1,[]))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM choice_masters").fetchone()[0],0)

    def test_processing_picker_explicit_confirmation(self):
        self.setup_processing_master()
        db=SimpleNamespace(conn=self.conn,master_values=lambda category:[r[0] for r in self.conn.execute("SELECT value FROM choice_masters WHERE category=?",(category,))])
        combo=Mock();combo.currentText.return_value='研削'
        msg=SimpleNamespace(Yes=1,No=2,warning=Mock(),question=Mock(return_value=2))
        self.ns['QMessageBox']=msg
        picker=self.ns['confirm_processing_picker']
        self.assertFalse(picker(None,db,combo,'社内製作',None,None))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM choice_masters").fetchone()[0],0)
        msg.question.return_value=1
        self.assertTrue(picker(None,db,combo,'社内製作',None,None))
        self.assertEqual(db.master_values('processing_details'),['研削'])
        combo.setCurrentText.assert_called_once_with('研削')
        msg.question.reset_mock()
        self.assertTrue(picker(None,db,combo,'社内製作',None,None))
        combo.currentText.return_value='過去の名称'
        self.assertTrue(picker(None,db,combo,'社内製作','社内製作','過去の名称'))
        self.assertTrue(picker(None,db,combo,'部品購入','部品購入','過去の名称'))
        combo.currentText.return_value=''
        self.assertTrue(picker(None,db,combo,'部品購入',None,None))
        msg.question.assert_not_called()
        combo.currentText.return_value='市販品手配'
        msg.question.return_value=2
        self.assertFalse(picker(None,db,combo,'部品購入',None,None))
        msg.question.assert_called_once()
        msg.question.return_value=1
        self.assertTrue(picker(None,db,combo,'部品購入',None,None))
        self.assertIn('市販品手配',db.master_values('processing_details'))

    def test_approved_processing_rolls_back_on_route_database_failure(self):
        self.setup_processing_master()
        db=SimpleNamespace(conn=self.conn)
        self.conn.execute("CREATE TRIGGER reject_new_step BEFORE INSERT ON route_master_steps BEGIN SELECT RAISE(ABORT,'test'); END")
        self.conn.commit()
        row=dict(part_no='M-1',route_name='標準',procurement_type='社内製作',process_order=10,processing_details='研削')
        with self.assertRaises(sqlite3.IntegrityError):
            self.ns['upsert_route_master_rows'](db,[row],'test',approved_processing={'研削'})
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM choice_masters").fetchone()[0],0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM route_masters WHERE part_no='M-1'").fetchone()[0],0)

    def test_new_route_requires_item_master_but_legacy_route_edit_allowed(self):
        db=SimpleNamespace(conn=self.conn)
        method=self.ns['upsert_route_master_rows']
        row={'part_no':'UNKNOWN','route_name':'標準工程','process_order':10}
        count,errors=method(db,[row],'test')
        self.assertEqual(count,0)
        self.assertTrue(errors)
        self.assertIsNone(self.conn.execute("SELECT 1 FROM route_masters WHERE part_no='UNKNOWN'").fetchone())
        count,errors=method(db,[dict(row,part_no='TEST-PART')],'test',skip_existing=False)
        self.assertEqual((count,errors),(1,[]))

    def test_shared_route_new_header_mapping(self):
        text='品番\t品名\t材質\t工程マスタ名\t工程数\t工程順\t手配区分\t加工内容\t標準発注先・作業区\t標準LT（日）\t工程備考\tマスタ備考\nM-1\t試験品\tSS400\t標準\t1\t10\t社内製作\t旋盤\t加工区\t3\t工程メモ\tマスタメモ'
        rows=self.map_route(self.ns['read_master_clipboard'](text))
        self.assertEqual(rows[0]['vendor'],'加工区')
        self.assertEqual(rows[0]['lead_time_days'],'3')
        self.assertEqual(rows[0]['notes'],'工程メモ')
        self.assertNotIn('part_name',rows[0])
        self.assertEqual(self.ns['upsert_route_master_rows'](SimpleNamespace(conn=self.conn),rows,'test'),(1,[]))
        self.assertEqual(tuple(self.conn.execute("SELECT lead_time_days, notes FROM route_master_steps WHERE processing_details='旋盤'").fetchone()),(3,'工程メモ'))

    def test_common_file_import_and_paste_same_headers(self):
        from master_headers import choice_import_text
        self.setup_processing_master()
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'masters.xlsx'
            with pd.ExcelWriter(path,engine='openpyxl') as writer:
                pd.DataFrame({'サマリー':['参照']}).to_excel(writer,sheet_name='サマリー',index=False)
                pd.DataFrame({'表示順':[42,50],'加工内容':['旋盤','研削']}).to_excel(writer,sheet_name='加工内容マスタ',index=False)
            data=self.ns['read_tabular_file'](str(path),{'加工内容':['加工内容','名称'],'表示順':['表示順']},('加工内容マスタ',))
            self.run_choice_paste('processing_details',choice_import_text(data.frame,['加工内容','表示順']))
        self.assertEqual([tuple(r) for r in self.conn.execute("SELECT value,sort_order FROM choice_masters ORDER BY sort_order")],[('旋盤',42),('研削',50)])

    def test_common_file_legacy_header_and_validation(self):
        from master_headers import choice_import_text
        self.assertEqual(choice_import_text(pd.DataFrame({'名称':['研削']}),['加工内容','表示順']),'加工内容\t表示順\r\n研削\t\r\n')
        with self.assertRaises(ValueError):
            choice_import_text(pd.DataFrame({'人物':['A']}),['加工内容','表示順'])
        with self.assertRaises(ValueError):
            choice_import_text(pd.DataFrame({'名称':['A'],'加工内容':['B']}),['加工内容','表示順'])

    def test_business_workbook_reads_named_sheets_and_old_headers(self):
        cases = [('生産計画','ORDER_HEADER_ALIASES',{'機種':['TEST'],'製番':['001'],'組立工程ID':['ID-001']},'series','製品シリーズ'),
                 ('部品表','BOM_HEADER_ALIASES',{'製番':['001'],'組立工程ID':['ID-001'],'品番':['A'],'数量':[2]},'quantity','個数'),
                 ('手配','PROCUREMENT_HEADER_ALIASES',{'製番':['001'],'組立工程ID':['ID-001'],'品番':['A'],'工程順':[10],'手配種別':['通常'],'発注先・作業区':['A社'],'計画納期':['2026-12-20']},'vendor','発注先')]
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'shared.xlsx'
            with pd.ExcelWriter(path,engine='openpyxl') as writer:
                pd.DataFrame({'サマリー':['参照']}).to_excel(writer,sheet_name='サマリー',index=False)
                for sheet,_,cols,_,_ in cases:
                    pd.DataFrame(cols).to_excel(writer,sheet_name=sheet,index=False)
            for sheet,alias_key,cols,key,legacy in cases:
                aliases=self.ns[alias_key]
                result=self.ns['read_tabular_file'](str(path),aliases,(sheet,))
                self.assertEqual(tuple(result.frame.columns),tuple(cols))
                self.assertIn(legacy,aliases[key])
                self.assertEqual(result.frame.iloc[0]['製番'],'001')

    def test_extra_routes_skipped_by_normal_import(self):
        from test_additional_procurement_schema import database_class
        self.conn.execute("""INSERT INTO procurements(part_id,process_order,created_at,updated_at,is_additional,route_id,additional_quantity,reason,proposer,approver) VALUES(1,10,'t','t',1,1,7,'補充','A','B')""")
        self.conn.commit()
        cls=database_class()
        db=cls.__new__(cls)
        db.conn=self.conn
        before=[tuple(r) for r in self.conn.execute('SELECT * FROM procurements ORDER BY id')]
        added,updated,errors=db.upsert_procurement_rows([dict(supply_kind='追加',production_no='2001',assembly_process='ID-001',part_no='TEST-PART',process_order=10,processing_details='not allowed')],'test')
        self.assertEqual((added,updated,len(errors)),(0,0,1))
        self.assertEqual(before,[tuple(r) for r in self.conn.execute('SELECT * FROM procurements ORDER BY id')])

    def test_shared_snapshot_import_uses_registered_status_not_display(self):
        from progress_procurement_snapshot import procurement_import_frame
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'snapshot.xlsx'
            with pd.ExcelWriter(path,engine='openpyxl') as writer:
                pd.DataFrame({'サマリー':['参照']}).to_excel(writer,sheet_name='サマリー',index=False)
                pd.DataFrame([{'製番':'2001','組立工程ID':'ID-001','品番':'TEST-PART','工程順':10,
                    '登録状態':'発注済','状態':'完了','進捗率':100,'手配進捗率':69}]).to_excel(writer,sheet_name='手配',index=False)
            aliases=self.ns['PROCUREMENT_HEADER_ALIASES']
            frame=self.ns['read_tabular_file'](str(path),aliases,('手配',)).frame
            frame=procurement_import_frame(frame)
            norm=self.ns['normalize_header']
            mapping={norm(a):key for key,values in aliases.items() for a in values}
            row={mapping[norm(c)]:v for c,v in frame.iloc[0].items() if norm(c) in mapping}
            self.assertEqual(row['status'],'発注済')
            self.assertNotIn('進捗率',row)

    def test_projected_completion_and_covered_demand_cannot_be_imported(self):
        from test_additional_procurement_schema import database_class
        cls=database_class()
        db=cls.__new__(cls)
        db.conn=self.conn
        before=[tuple(r) for r in self.conn.execute('SELECT * FROM procurements ORDER BY id')]
        base=dict(production_no='2001',assembly_process='ID-001',part_no='TEST-PART',process_order=10)
        rows=[dict(base,status='完了'),dict(base,supply_kind='まとめ手配参照',status='出庫済')]
        result=db.upsert_procurement_rows(rows,'test')
        self.assertEqual(result[:2],(0,0))
        self.assertEqual(len(result[2]),2)
        self.assertIn('実績から登録',result[2][0])
        self.assertEqual(before,[tuple(r) for r in self.conn.execute('SELECT * FROM procurements ORDER BY id')])

    def test_execution_snapshot_reference_sheet_cannot_be_imported(self):
        marker='参照専用（取込不可）'
        frame=pd.DataFrame([{'製番':'2001','組立工程ID':'ID-001','機種':'TEST-MODEL','状態':'完了',marker:'参照専用'}])
        normal=frame.drop(columns=marker)
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'share.xlsx'
            with pd.ExcelWriter(path,engine='openpyxl') as writer:
                frame.to_excel(writer,sheet_name='組立実績',index=False)
                normal.to_excel(writer,sheet_name='生産計画',index=False)
            read=self.ns['read_tabular_file']
            aliases=self.ns['ORDER_HEADER_ALIASES']
            self.assertEqual(read(str(path),aliases,('生産計画',)).frame.iloc[0]['製番'],'2001')
            for dest in ('組立実績','部品表'):
                with self.assertRaisesRegex(ValueError,'参照専用'):
                    read(str(path),aliases,(dest,))
            csv_path=Path(tmp)/'reference.csv'
            frame.to_csv(csv_path,index=False,encoding='utf-8-sig')
            with self.assertRaisesRegex(ValueError,'参照専用'):
                read(str(csv_path),aliases,('生産計画',))
            with self.assertRaisesRegex(ValueError,'参照専用'):
                self.ns['read_master_clipboard'](frame.to_csv(index=False,sep='\t'))
