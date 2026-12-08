import sqlite3
import unittest
from test_db_fixture import make_test_db
from manual_part_entry import preview_file_parts, insert_file_parts, PartEntryError

class PartFileEntryTests(unittest.TestCase):
    def setUp(self):
        self.c = make_test_db(); self.addCleanup(self.c.close)
    def row(self, no='NEW', assembly='ID-001', prod='2001', qty='2'):
        return dict(production_no=prod, assembly_process=assembly, part_no=no, quantity=qty)
    def test_multiple_targets_without_steps(self):
        rows=[self.row(),self.row(assembly='ID-002'), self.row(prod='2003',assembly='Legacy')]
        good,bad=preview_file_parts(self.c,rows); self.assertFalse(bad)
        ids=insert_file_parts(self.c,rows,good); self.assertEqual(len(ids),3)
        for pid,oid in zip(ids,[1,2,3]):
            self.assertEqual(self.c.execute('SELECT production_order_id FROM parts WHERE id=?',(pid,)).fetchone()[0],oid)
            self.assertEqual(self.c.execute('SELECT count(*) FROM procurements WHERE part_id=?',(pid,)).fetchone()[0],0)
    def test_existing_and_duplicate(self):
        rows=[self.row('TEST-PART'),self.row(),self.row(),self.row(assembly='ID-002')]
        good,bad=preview_file_parts(self.c,rows); self.assertEqual([x[0] for x in bad],[1,3]); self.assertEqual([x[0] for x in good],[2,4]); insert_file_parts(self.c,rows,good)
        self.assertEqual(self.c.execute('SELECT quantity FROM parts WHERE id=1').fetchone()[0],2)
    def test_unknown_and_invalid(self):
        rows=[self.row(assembly='missing'),self.row(qty='0'),self.row(prod=''),self.row()]
        good,bad=preview_file_parts(self.c,rows); self.assertEqual([x[0] for x in bad],[1,2,3]); self.assertEqual(len(good),1)
    def test_stale(self):
        rows=[self.row()]; good,_=preview_file_parts(self.c,rows); insert_file_parts(self.c,rows,good)
        with self.assertRaises(PartEntryError): insert_file_parts(self.c,rows,good)
    def test_atomic_across_targets(self):
        self.c.execute("CREATE TRIGGER fail_insert BEFORE INSERT ON parts WHEN NEW.part_no='FAIL' BEGIN SELECT RAISE(ABORT,'test'); END"); self.c.commit()
        rows=[self.row(),self.row('FAIL',assembly='ID-002')]; good,_=preview_file_parts(self.c,rows)
        with self.assertRaises(sqlite3.Error): insert_file_parts(self.c,rows,good)
        self.assertEqual(self.c.execute('SELECT count(*) FROM parts').fetchone()[0],2)
