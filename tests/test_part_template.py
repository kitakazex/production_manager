import csv
import tempfile
import unittest
from pathlib import Path
from test_db_fixture import make_test_db
from manual_part_entry import write_part_template, preview_file_parts, PartEntryError

class PartTemplateTests(unittest.TestCase):
    def setUp(self):
        self.c = make_test_db(); self.addCleanup(self.c.close)
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        self.path = Path(d.name)/'template.csv'
    def read(self, target):
        write_part_template(self.c, self.path, target)
        self.assertTrue(self.path.read_bytes().startswith(b'\xef\xbb\xbf'))
        with self.path.open(encoding='utf-8-sig', newline='') as f: return list(csv.reader(f))
    def test_empty(self):
        self.assertEqual(self.read(None), [['製番','組立工程ID','品番','品名','個数','図番','材質','備考']])
    def test_selected(self):
        self.assertEqual(self.read(1)[1], ['2001','ID-001','','','','','',''])
    def test_all(self):
        rows=self.read('all')[1:]
        self.assertEqual({tuple(r[:2]) for r in rows}, {('2001','ID-001'),('2001','ID-002'),('2003','Legacy')})
        self.assertEqual(self.c.execute('SELECT count(*) FROM parts').fetchone()[0],2)
    def test_missing(self):
        with self.assertRaises(PartEntryError): self.read(999)
        self.assertFalse(self.path.exists())
    def test_error_values(self):
        _, errors=preview_file_parts(self.c,[dict(production_no='2001',assembly_process='基礎組立',part_no='NEW',quantity='1')])
        for v in ('2001','基礎組立','ID-001','ID-002'): self.assertIn(v,errors[0][1])
