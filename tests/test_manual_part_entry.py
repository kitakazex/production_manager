import sqlite3
import unittest
from test_db_fixture import make_test_db
from manual_part_entry import preview_parts, insert_parts, PartEntryError

class ManualPartEntryTests(unittest.TestCase):
    def setUp(self):
        self.c=make_test_db(); self.addCleanup(self.c.close)
    def row(self,no='NEW',qty='2',**kwargs):
        return dict(part_no=no,quantity=qty,**kwargs)
    def test_insert(self):
        rows=[self.row(part_name='Test',notes='出図漏れ'),self.row('NEW2','3')]
        v,e=preview_parts(self.c,1,rows); self.assertFalse(e)
        ids=insert_parts(self.c,1,rows,v); self.assertEqual(len(ids),2)
        self.assertEqual(self.c.execute('SELECT quantity,notes FROM parts WHERE id=?',(ids[0],)).fetchone(),(2,'出図漏れ'))
        self.assertEqual(self.c.execute('SELECT count(*) FROM procurements WHERE part_id=?',(ids[0],)).fetchone()[0],0)
    def test_existing_unchanged(self):
        rows=[self.row('TEST-PART','99'),self.row()]; v,e=preview_parts(self.c,1,rows)
        self.assertEqual(len(e),1); insert_parts(self.c,1,rows,v)
        self.assertEqual(self.c.execute('SELECT quantity FROM parts WHERE id=1').fetchone()[0],2)
        self.assertEqual(self.c.execute('SELECT count(*) FROM procurements WHERE part_id=1').fetchone()[0],1)
    def test_other_assembly_not_moved(self):
        rows=[self.row('TEST-PART-B')]; v,e=preview_parts(self.c,1,rows); self.assertFalse(e)
        insert_parts(self.c,1,rows,v)
        self.assertEqual(self.c.execute('SELECT production_order_id FROM parts WHERE id=2').fetchone()[0],2)
    def test_bad_and_blank_rows(self):
        v,e=preview_parts(self.c,1,[{},self.row('',2),self.row('A','0'),self.row('B','1.5'),self.row('C','-1'),self.row('D','2')]); self.assertEqual(len(v),1); self.assertEqual(len(e),4)
    def test_duplicate_input(self):
        v,e=preview_parts(self.c,1,[self.row(),self.row()]); self.assertEqual(len(v),1); self.assertEqual(len(e),1)
    def test_stale_review(self):
        rows=[self.row()]; v,_=preview_parts(self.c,1,rows); insert_parts(self.c,1,rows,v)
        with self.assertRaises(PartEntryError): insert_parts(self.c,1,rows,v)
    def test_rollback(self):
        self.c.execute("CREATE TRIGGER fail_new BEFORE INSERT ON parts WHEN NEW.part_no='FAIL' BEGIN SELECT RAISE(ABORT,'test'); END"); self.c.commit()
        rows=[self.row(),self.row('FAIL')]; v,_=preview_parts(self.c,1,rows)
        with self.assertRaises(sqlite3.Error): insert_parts(self.c,1,rows,v)
        self.assertEqual(self.c.execute("SELECT count(*) FROM parts WHERE part_no='NEW'").fetchone()[0],0)
    def test_missing_order(self):
        with self.assertRaises(PartEntryError): preview_parts(self.c,999,[self.row()])
    def test_bulk_demand_unchanged(self):
        from bulk_procurement_orders import ensure_bulk_orders
        ensure_bulk_orders(self.c)
        with self.c:
            self.c.execute("""INSERT INTO bulk_procurement_orders
                (id,order_no,part_no,quantity,earliest_start,planned_start,planned_due,duration,minimum_quantity,route_json)
                VALUES(1,'BULK-000001','TEST-PART',2,'2026-12-01','2026-12-02','2026-12-18',2,1,'[]')""")
            self.c.execute("INSERT INTO bulk_procurement_demands VALUES(1,1,'2001','ID-001',2,'2026-12-18')")
        before = self.c.execute('SELECT * FROM bulk_procurement_demands').fetchall()
        rows=[self.row('TEST-PART','99'),self.row('NEW')]; v,e=preview_parts(self.c,1,rows)
        self.assertEqual(len(e),1); insert_parts(self.c,1,rows,v)
        self.assertEqual(self.c.execute('SELECT * FROM bulk_procurement_demands').fetchall(),before)
        self.assertEqual(self.c.execute('SELECT quantity FROM parts WHERE id=1').fetchone()[0],2)
