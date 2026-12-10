import sqlite3
import unittest
import tempfile
from pathlib import Path
from assembly_master_import import HEADERS, parse_rows, register_rows, read_csv_text, read_import_file
from assembly_master_store import ensure_assembly_master_tables

class AssemblyMasterImportTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        self.addCleanup(self.conn.close)
        ensure_assembly_master_tables(self.conn)

    def test_csv_and_tsv(self):
        for sep in (',', '\t'):
            rows = parse_rows(sep.join(HEADERS)+'\n'+sep.join(('MODEL-A','10','基礎組立','3','','0','未設定','備考')), sep)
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
        header = ','.join(HEADERS[:4])
        for data in ('A,10,組立,-1', 'A,10,組立,1.5', 'A,10,,1', 'A,10,組立,3651', 'A,10,組立'):
            with self.subTest(data=data), self.assertRaises(ValueError):
                parse_rows(header+'\n'+data, ',')
        with self.assertRaises(ValueError):
            parse_rows('工程ID,'+header+'\nID-001,A,10,組立,1', ',')

    def test_rollback_duplicate(self):
        header = ','.join(HEADERS[:4])
        first = parse_rows(header+'\nA,10,組立,1', ',')
        register_rows(self.conn, first)
        before = list(self.conn.iterdump())
        rows = parse_rows(header+'\nB,20,組立,2\nA,10,組立,1', ',')
        with self.assertRaises(ValueError):
            register_rows(self.conn, rows)
        self.assertEqual(before, list(self.conn.iterdump()))

    def test_file_encoding(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'master.csv'
            text = ','.join(HEADERS[:4])+'\nA,10,組立,1'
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
            ws.append(['工程ID', *HEADERS])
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
            ws.append(['工程ID', *HEADERS[:4]])
            ws.append([None, 'A', 10, '組立', 2])
            wb.save(p)
            self.assertEqual(read_import_file(p)[0]['series'], 'A')
            ws['A2'] = 'ID-001'
            wb.save(p)
            wb.close()
            with self.assertRaises(ValueError):
                read_import_file(p)

    def test_csv_file_dispatch(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'master.csv'
            p.write_text(','.join(HEADERS[:4])+'\nA,10,組立,1', encoding='utf-8')
            self.assertEqual(read_import_file(p)[0]['lead_time_days'], 1)
