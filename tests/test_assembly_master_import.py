import sqlite3
import unittest
import tempfile
from pathlib import Path
from assembly_master_import import HEADERS, REQUIRED_HEADERS, parse_rows, register_rows, read_csv_text, read_import_file
from assembly_master_store import ensure_assembly_master_tables

class AssemblyMasterImportTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        self.addCleanup(self.conn.close)
        ensure_assembly_master_tables(self.conn)

    def test_csv_and_tsv(self):
        for sep in (',', '\t'):
            rows = parse_rows(sep.join(('機種','標準工程順','工程名','標準組立LT（日）','集結→出庫（日）','出庫LT（日）','出庫→組立（日）','備考'))+'\n'+sep.join(('MODEL-A','10','基礎組立','3','','0','未設定','備考')), sep)
            self.assertIsNone(rows[0]['collection_gap_days'])
            self.assertEqual(rows[0]['issue_lead_days'], 0)
            self.assertIsNone(rows[0]['assembly_gap_days'])
        ids = register_rows(self.conn, rows)
        self.assertEqual(ids, [1])
        self.assertEqual(self.conn.execute('SELECT assembly_process, issue_lead_days, collection_gap_days FROM assembly_process_masters').fetchone(), ('ID-001', 0, None))

    def test_minimal_reordered_headers(self):
        rows = parse_rows('工程名,標準組立LT（日）,機種,標準工程順\n組立,2,A,10', ',')
        self.assertEqual(rows[0]['process_name'], '組立')
        self.assertIsNone(rows[0]['issue_lead_days'])

    def test_id_and_invalid_values(self):
        header = ','.join(REQUIRED_HEADERS)
        for data in ('A,10,組立,-1', 'A,10,組立,1.5', 'A,10,,1', 'A,10,組立,3651', 'A,10,組立'):
            with self.subTest(data=data), self.assertRaises(ValueError):
                parse_rows(header+'\n'+data, ',')
        with self.assertRaises(ValueError):
            parse_rows('工程ID,'+header+'\nINVALID,A,10,組立,1', ',')

    def test_skip_duplicate(self):
        header = ','.join(REQUIRED_HEADERS)
        first = parse_rows(header+'\nA,10,組立,1', ',')
        register_rows(self.conn, first)
        rows = parse_rows(header+'\nB,20,組立,2\nA,10,組立,9\nB,20,組立,8\nC,30,組立,3', ',')
        skipped=[]
        self.assertEqual(register_rows(self.conn,rows,skipped=skipped),[2,3])
        self.assertEqual(len(skipped),2)
        self.assertEqual(self.conn.execute('SELECT series,lead_time_days FROM assembly_process_masters ORDER BY id').fetchall(),[('A',1),('B',2),('C',3)])

    def test_file_encoding(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'master.csv'
            text = ','.join(REQUIRED_HEADERS)+'\nA,10,組立,1'
            for enc in ('utf-8-sig', 'cp932'):
                p.write_bytes(text.encode(enc))
                self.assertEqual(read_csv_text(p), text)

    def test_xlsx_named_sheet(self):
        from openpyxl import Workbook
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'master.xlsx'
            wb = Workbook()
            wb.active.title = 'サマリー'
            ws = wb.create_sheet('組立工程マスタ')
            ws.append(['工程ID', *('機種','標準工程順','工程名','標準組立LT（日）','集結→出庫（日）','出庫LT（日）','出庫→組立（日）','備考')])
            ws.append([None, 'A', 10, '組立', 2, None, 0, None, '備考'])
            wb.save(p)
            wb.close()
            rows = read_import_file(p)
            self.assertIsNone(rows[0]['collection_gap_days'])
            self.assertEqual(rows[0]['issue_lead_days'], 0)
            self.assertEqual(register_rows(self.conn, rows), [1])

    def test_xlsx_active_sheet_and_invalid_id(self):
        from openpyxl import Workbook
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'master.xlsx'
            wb = Workbook()
            ws = wb.active
            ws.append(['工程ID', *REQUIRED_HEADERS])
            ws.append([None, 'A', 10, '組立', 2])
            wb.save(p)
            self.assertEqual(read_import_file(p)[0]['series'], 'A')
            ws['A2'] = 'INVALID'
            wb.save(p)
            wb.close()
            with self.assertRaises(ValueError):
                read_import_file(p)

    def test_csv_file_dispatch(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'master.csv'
            p.write_text(','.join(REQUIRED_HEADERS)+'\nA,10,組立,1', encoding='utf-8')
            self.assertEqual(read_import_file(p)[0]['lead_time_days'], 1)

    def test_forward_reference_remaps_exported_ids(self):
        register_rows(self.conn, parse_rows('機種,標準工程順,工程名,標準組立LT（日）\nOTHER,10,別機種,1', ','))
        rows = parse_rows('工程ID,機種,標準工程順,工程名,標準組立LT（日）,組立区分,供給先Assy\nID-007,A,10,ユニット,1,Sub Assy,ID-001 / 総合\nID-001,A,20,総合,2,Assy,—', ',')
        ids = register_rows(self.conn, rows)
        self.assertEqual(ids, [2,3])
        self.assertEqual(self.conn.execute('SELECT assembly_kind,supply_to_master_id FROM assembly_process_masters WHERE id=2').fetchone(), ('Sub Assy',3))

    def test_new_sub_can_reference_skipped_existing_assy(self):
        header='工程ID,機種,標準工程順,工程名,標準組立LT（日）,組立区分,供給先Assy'
        register_rows(self.conn,parse_rows(header+'\nID-001,A,20,総合,2,Assy,',','))
        rows=parse_rows(header+'\nID-009,A,10,ユニット,1,Sub Assy,ID-050 / 総合\nID-050,A,20,総合,99,Assy,',',')
        skipped=[]
        self.assertEqual(register_rows(self.conn,rows,skipped=skipped),[2])
        self.assertEqual(len(skipped),1)
        self.assertEqual(self.conn.execute('SELECT lead_time_days FROM assembly_process_masters WHERE id=1').fetchone()[0],2)
        self.assertEqual(self.conn.execute('SELECT supply_to_master_id FROM assembly_process_masters WHERE id=2').fetchone()[0],1)

    def test_duplicate_target_with_incompatible_kind_skips_dependent_only(self):
        header='工程ID,機種,標準工程順,工程名,標準組立LT（日）,組立区分,供給先Assy'
        register_rows(self.conn,parse_rows(header+'\nID-001,A,20,総合,2,,',','))
        rows=parse_rows(header+'\nID-009,A,10,ユニット,1,Sub Assy,ID-050 / 総合\nID-050,A,20,総合,99,Assy,\nID-060,B,10,別工程,1,Assy,',',')
        skipped=[]
        self.assertEqual(len(register_rows(self.conn,rows,skipped=skipped)),1)
        self.assertEqual(len(skipped),2)
        self.assertEqual(self.conn.execute('SELECT series,process_name,assembly_kind FROM assembly_process_masters ORDER BY id').fetchall(),[('A','総合',None),('B','別工程','Assy')])

    def test_invalid_supply_rolls_back(self):
        rows = parse_rows('機種,標準工程順,工程名,標準組立LT（日）,組立区分,供給先Assy\nA,10,ユニット,1,Sub Assy,総合\nB,20,総合,2,Assy,', ',')
        with self.assertRaises(ValueError):
            register_rows(self.conn, rows)
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM assembly_process_masters').fetchone()[0],0)

    def test_blank_ids_name_reference(self):
        rows = parse_rows('機種,標準工程順,工程名,標準組立LT（日）,組立区分,供給先Assy\nA,10,ユニット,1,Sub Assy,総合\nA,20,総合,2,Assy,', ',')
        register_rows(self.conn, rows)
        self.assertEqual(self.conn.execute('SELECT supply_to_master_id FROM assembly_process_masters WHERE id=1').fetchone()[0],2)

    def test_actual_screen_column_order_all_three_entrypoints(self):
        import csv
        import io
        from openpyxl import Workbook
        rows = [
            ['工程ID',*HEADERS],
            ['ID-1','MODEL',10,'ユニット','SubAssy','ＩＤ－２／総合',3,None,0,None,'備考'],
            ['ID-2','MODEL',20,'総合','Ａｓｓｙ','－',5,None,None,None,''],
        ]
        with tempfile.TemporaryDirectory() as d:
            d=Path(d)
            for mode in ('csv','xlsx','paste'):
                with sqlite3.connect(':memory:') as conn:
                    ensure_assembly_master_tables(conn)
                    if mode=='xlsx':
                        p=d/'master.xlsx';wb=Workbook();ws=wb.active
                        for row in rows:ws.append(row)
                        wb.save(p);wb.close();parsed=read_import_file(p)
                    else:
                        buf=io.StringIO();csv.writer(buf,delimiter=',' if mode=='csv' else '\t').writerows(rows)
                        if mode=='csv':
                            p=d/'master.csv';p.write_text(buf.getvalue(),encoding='utf-8-sig');parsed=read_import_file(p)
                        else:parsed=parse_rows(buf.getvalue(),'\t')
                    self.assertEqual(parsed[0]['assembly_kind'],'Sub Assy')
                    self.assertEqual(parsed[0]['supply_to'],'ID-002 / 総合')
                    ids=register_rows(conn,parsed)
                    self.assertEqual(conn.execute('SELECT assembly_kind,supply_to_master_id FROM assembly_process_masters WHERE id=?',(ids[0],)).fetchone(),('Sub Assy',ids[1]))
                    self.assertEqual(conn.execute('SELECT assembly_kind FROM assembly_process_masters WHERE id=?',(ids[1],)).fetchone()[0],'Assy')

    def test_header_normalization_and_duplicate_alias_rejected(self):
        rows = parse_rows('機種,標準工程順,工程名,組立区分,供給先 Ａｓｓｙ,標準組立LT(日)\nA,10,組立,Assy,,2',',')
        self.assertEqual(rows[0]['assembly_kind'],'Assy')
        with self.assertRaises(ValueError):
            parse_rows('機種,標準工程順,工程名,組立区分,供給先Assy,供給先 Ａｓｓｙ,標準組立LT(日)\nA,10,組立,Assy,,,2',',')
