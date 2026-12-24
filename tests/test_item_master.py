import sqlite3
import tempfile
import unittest
from pathlib import Path
from openpyxl import Workbook
from test_db_fixture import make_test_db
from item_master import (get_item,save_item,delete_item,register_items,candidate_items,
                         register_candidates,read_item_file,parse_item_rows)
from manual_part_entry import preview_parts,insert_parts,PartEntryError


class ItemMasterTests(unittest.TestCase):
    def setUp(self):
        self.c=make_test_db()
        self.addCleanup(self.c.close)

    def test_no_auto_migration_and_candidate_conflict(self):
        self.assertIsNone(get_item(self.c,'TEST-PART'))
        self.c.execute("UPDATE parts SET part_name='軸',material='S45C' WHERE id=1")
        self.c.execute("UPDATE parts SET part_no='TEST-PART',part_name='別名',material='SCM440' WHERE id=2")
        self.c.commit()
        candidate=next(r for r in candidate_items(self.c) if r[0]=='TEST-PART')
        self.assertTrue(candidate[3])
        with self.assertRaises(ValueError):register_candidates(self.c,[candidate[:3]])
        self.assertIsNone(get_item(self.c,'TEST-PART'))

    def test_confirmed_candidate_and_master_change_no_fact_change(self):
        self.c.execute("UPDATE parts SET part_name='軸',material='S45C' WHERE id=1")
        self.c.commit()
        candidate=next(r for r in candidate_items(self.c) if r[0]=='TEST-PART')
        register_candidates(self.c,[candidate[:3]])
        save_item(self.c,'TEST-PART','新しい標準名','SCM440',edit=True)
        self.assertEqual(tuple(get_item(self.c,'TEST-PART')),('TEST-PART','新しい標準名','SCM440'))
        self.assertEqual(self.c.execute("SELECT part_name,material FROM parts WHERE id=1").fetchone(),('軸','S45C'))
        with self.assertRaises(ValueError):delete_item(self.c,'TEST-PART')

    def test_import_duplicates_skip_and_continue(self):
        save_item(self.c,'A','名称A')
        skipped=[]
        rows=parse_item_rows('品番,品名,材質\nB,名称B,\nA,上書き,\nB,別名,\nC,名称C,')
        self.assertEqual(register_items(self.c,rows,skipped=skipped),2)
        self.assertEqual(skipped,['A','B'])
        self.assertEqual(get_item(self.c,'B')[1],'名称B')
        self.assertEqual(get_item(self.c,'C')[1],'名称C')
        self.assertEqual(get_item(self.c,'A')[1],'名称A')

    def test_file_and_paste(self):
        self.assertEqual(parse_item_rows('材料\t品名\t品番\nSS400\tブラケット\t001','\t'),[('001','ブラケット','SS400')])
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'test.xlsx';wb=Workbook();wb.active.title='サマリー'
            ws=wb.create_sheet('品目マスタ');ws.append(['品番','品名','材質']);ws.append(['001','ブラケット','SS400'])
            wb.save(path);wb.close()
            self.assertEqual(read_item_file(path),[('001','ブラケット','SS400')])
            csvpath=Path(d)/'test.csv';csvpath.write_bytes('品番,品名,材質\n002,主軸,S45C'.encode('cp932'))
            self.assertEqual(read_item_file(csvpath),[('002','主軸','S45C')])

    def test_fill_only_blank_on_new_requirement_and_recheck(self):
        save_item(self.c,'A','標準名','SS400')
        rows=[{'part_no':'A','quantity':'2','part_name':'個別名'}]
        valid,err=preview_parts(self.c,1,rows)
        self.assertFalse(err);self.assertEqual(valid[0][1][:5],('A','個別名',2,'','SS400'))
        save_item(self.c,'A','新標準','SCM440',edit=True)
        with self.assertRaises(PartEntryError):insert_parts(self.c,1,rows,valid)
        valid,_=preview_parts(self.c,1,rows);ids=insert_parts(self.c,1,rows,valid)
        self.assertEqual(self.c.execute('SELECT part_name,material FROM parts WHERE id=?',ids).fetchone(),('個別名','SCM440'))

    def test_unused_deletion(self):
        save_item(self.c,'A','名称A')
        delete_item(self.c,'A')
        self.assertIsNone(get_item(self.c,'A'))
