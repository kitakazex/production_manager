import sqlite3
import unittest
from vendor_classification import ensure_vendor_classification, validate_owner_kind

class VendorClassificationTest(unittest.TestCase):
    def setUp(self):
        self.c=sqlite3.connect(':memory:')
        self.addCleanup(self.c.close)
        self.c.execute('CREATE TABLE vendor_masters(id INTEGER PRIMARY KEY, vendor_name TEXT)')
        self.c.execute("INSERT INTO vendor_masters VALUES(1,'既存会社')")
    def test_migration_preserves_existing(self):
        ensure_vendor_classification(self.c)
        self.assertEqual(self.c.execute('SELECT * FROM vendor_masters').fetchone(),(1,'既存会社',''))
    def test_repeat_preserves_classification(self):
        ensure_vendor_classification(self.c)
        self.c.execute("UPDATE vendor_masters SET owner_kind='社内'")
        ensure_vendor_classification(self.c)
        self.assertEqual(self.c.execute('SELECT owner_kind FROM vendor_masters').fetchone()[0],'社内')
    def test_constraints(self):
        ensure_vendor_classification(self.c)
        for value in ('','社内','社外'):
            self.assertEqual(validate_owner_kind(value),value)
            self.c.execute('UPDATE vendor_masters SET owner_kind=?',(value,))
        with self.assertRaises(ValueError): validate_owner_kind('不明')
        with self.assertRaises(sqlite3.IntegrityError): self.c.execute("UPDATE vendor_masters SET owner_kind='不明'")
