import sqlite3
import unittest
from vendor_classification import resolve_vendor_name

class VendorNameResolutionTests(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(':memory:')
        self.addCleanup(self.c.close)
        self.c.execute('CREATE TABLE vendor_masters(vendor_code TEXT UNIQUE COLLATE NOCASE, vendor_name TEXT UNIQUE COLLATE NOCASE)')
        self.c.executemany('INSERT INTO vendor_masters VALUES(?,?)',[('V001','第一加工課'),('V002','ABC 工業')])
    def test_name(self):
        self.assertEqual(resolve_vendor_name(self.c,' ABC 工業 '),'ABC 工業')
        self.assertEqual(resolve_vendor_name(self.c,'abc 工業'),'ABC 工業')
    def test_legacy(self):
        self.assertEqual(resolve_vendor_name(self.c,'V001 第一加工課'),'第一加工課')
        self.assertIsNone(resolve_vendor_name(self.c,'V003 第一加工課'))
    def test_exact_name_precedence(self):
        self.c.execute("INSERT INTO vendor_masters VALUES('V004','V001 第一加工課')")
        self.assertEqual(resolve_vendor_name(self.c,'V001 第一加工課'),'V001 第一加工課')
    def test_blank_unknown(self):
        for value in ('',None,'未登録会社'):
            self.assertIsNone(resolve_vendor_name(self.c,value))
