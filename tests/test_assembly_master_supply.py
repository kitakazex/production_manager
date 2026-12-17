import sqlite3
import unittest

from assembly_master_store import (ensure_assembly_master_tables, save_assembly_master,
                                   save_assembly_supply, delete_assembly_master,
                                   list_assembly_masters)


class AssemblyMasterSupplyTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        self.conn.execute('PRAGMA foreign_keys=ON')
        self.addCleanup(self.conn.close)
        ensure_assembly_master_tables(self.conn)
        self.source = self.add('M', 10, '駆動')
        self.other = self.add('M', 20, '制御')
        self.target = self.add('M', 30, '総合')
        self.early = self.add('M', 5, '先行')
        self.foreign = self.add('N', 40, '別機種')
        for item in (self.target,self.early,self.foreign):
            save_assembly_supply(self.conn,item,'Assy',None)

    def add(self, series, order, name):
        return save_assembly_master(self.conn,series=series,process_order=order,process_name=name,lead_time_days=2)

    def read(self, item):
        return self.conn.execute('SELECT assembly_kind,supply_to_master_id FROM assembly_process_masters WHERE id=?',(item,)).fetchone()

    def test_explicit_classification_and_multiple_sources(self):
        self.assertEqual(self.read(self.source),(None,None))
        save_assembly_supply(self.conn,self.source,'Sub Assy',None)
        self.assertEqual(self.read(self.source),('Sub Assy',None))
        save_assembly_supply(self.conn,self.source,'Sub Assy',self.target,expected=('Sub Assy',None))
        save_assembly_supply(self.conn,self.other,'Sub Assy',self.target)
        self.assertEqual(self.read(self.source),('Sub Assy',self.target))
        self.assertEqual(self.read(self.other),('Sub Assy',self.target))
        self.assertEqual(self.read(self.target),('Assy',None))
        self.assertEqual(len(list_assembly_masters(self.conn)),5)
        self.assertFalse(save_assembly_supply(self.conn,self.source,'Sub Assy',self.target))

    def test_invalid_destination_and_stale_rejected(self):
        for kind,dest in [('Sub Assy',self.source),('Sub Assy',self.early),('Sub Assy',self.foreign),('Sub Assy',self.other),('Sub Assy',999),('Assy',self.target),(None,self.target),('不明',None)]:
            with self.assertRaises(ValueError):
                save_assembly_supply(self.conn,self.source,kind,dest)
            self.assertEqual(self.read(self.source),(None,None))
        save_assembly_supply(self.conn,self.source,'Sub Assy',self.target)
        with self.assertRaises(ValueError):
            save_assembly_supply(self.conn,self.source,None,None,expected=(None,None))
        self.assertEqual(self.read(self.source),('Sub Assy',self.target))

    def test_target_and_source_edit_protection(self):
        save_assembly_supply(self.conn,self.source,'Sub Assy',self.target)
        for kind in (None,'Sub Assy'):
            with self.assertRaises(ValueError):
                save_assembly_supply(self.conn,self.target,kind,None)
        for item,series,order in [(self.target,'N',30),(self.target,'M',5),(self.source,'N',10),(self.source,'M',35)]:
            with self.assertRaises(ValueError):
                save_assembly_master(self.conn,item_id=item,series=series,process_order=order,process_name='変更',lead_time_days=2)
        with self.assertRaises(ValueError):
            delete_assembly_master(self.conn,self.target)
        save_assembly_master(self.conn,item_id=self.target,series='M',process_order=40,process_name='総合改',lead_time_days=3)
        self.assertEqual(self.read(self.source),('Sub Assy',self.target))
        save_assembly_supply(self.conn,self.source,'Sub Assy',None)
        delete_assembly_master(self.conn,self.target)
        self.assertIsNone(self.read(self.target))

    def test_upgrade_preserves_existing_master_and_plan(self):
        c=sqlite3.connect(':memory:'); self.addCleanup(c.close)
        c.executescript('''CREATE TABLE assembly_process_masters(id INTEGER PRIMARY KEY,series TEXT,assembly_process TEXT,process_order INTEGER,process_name TEXT,lead_time_days INTEGER,notes TEXT,created_at TEXT,updated_at TEXT);
            INSERT INTO assembly_process_masters VALUES(7,'M','ID-007',10,'既存',2,'備考','t','t');
            CREATE TABLE production_orders(id INTEGER PRIMARY KEY,state TEXT,assembly_process TEXT);
            INSERT INTO production_orders VALUES(3,'完了','ID-007');''')
        before=c.execute('SELECT * FROM production_orders').fetchall()
        ensure_assembly_master_tables(c); ensure_assembly_master_tables(c)
        self.assertEqual(c.execute('SELECT id,process_name,assembly_kind,supply_to_master_id FROM assembly_process_masters').fetchone(),(7,'既存',None,None))
        save_assembly_supply(c,7,'Sub Assy',None)
        self.assertEqual(c.execute('SELECT * FROM production_orders').fetchall(),before)


if __name__=='__main__':
    unittest.main()
