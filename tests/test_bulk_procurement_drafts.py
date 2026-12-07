import sqlite3
import unittest
from test_db_fixture import make_test_db
from datetime import date
from seed_bulk_demo import seed, COMMON
from procurement_requirements import search_requirements
from bulk_procurement_candidates import save_draft, load_draft, list_drafts, evaluate, save_minimum, rename_draft, delete_draft
from working_calendar import WorkingCalendar

class DraftTests(unittest.TestCase):
    def setUp(self):
        self.conn=make_test_db()
        seed(self.conn)
        self.rows=search_requirements(self.conn,part=COMMON)[:2]
        self.start=date(2026,12,7)
    def tearDown(self): self.conn.close()
    def test_roundtrip_and_multiple(self):
        c=self.conn
        old={t:c.execute('SELECT * FROM '+t).fetchall() for t in ('production_orders','parts','procurements')}
        a=save_draft(c,'案A',self.rows,self.start,5)
        b=save_draft(c,'案B',self.rows,self.start,12)
        self.assertNotEqual(a,b)
        self.assertEqual(len(list_drafts(c)),2)
        name,part,rows,start,n,changed,qchanged,history=load_draft(c,a)
        self.assertEqual((name,part,rows,start,n,changed,qchanged),('案A',COMMON,self.rows,self.start,5,False,False))
        self.assertEqual(history['quantity'],30)
        save_draft(c,'案A改訂',rows,start,6,a)
        self.assertEqual(load_draft(c,a)[4],6)
        for t,data in old.items(): self.assertEqual(c.execute('SELECT * FROM '+t).fetchall(),data)
    def test_quantity_change(self):
        c=self.conn; a=save_draft(c,'案',self.rows,self.start,5)
        c.execute('UPDATE parts SET quantity=quantity+1 WHERE id=?',(self.rows[0][0],)); c.commit()
        loaded=load_draft(c,a)
        self.assertIsNone(loaded[4]); self.assertTrue(loaded[5]); self.assertTrue(loaded[6])
        with self.assertRaises(ValueError): save_draft(c,'旧情報',self.rows,self.start,5)
        self.assertEqual(len(list_drafts(c)),1)
    def test_latest_minimum(self):
        c=self.conn; a=save_draft(c,'案',self.rows,self.start,5)
        save_minimum(c,COMMON,31)
        loaded=load_draft(c,a)
        self.assertIn('まとめ手配候補',loaded[7]['state'])
        self.assertIn('最小個数未満',evaluate(loaded[2],31,loaded[3],loaded[4],WorkingCalendar.load(c))[-1])
    def test_deleted_selection(self):
        c=self.conn; a=save_draft(c,'案',self.rows,self.start,5)
        c.execute('DELETE FROM procurements WHERE part_id=?',(self.rows[0][0],)); c.execute('DELETE FROM parts WHERE id=?',(self.rows[0][0],)); c.commit()
        loaded=load_draft(c,a)
        self.assertEqual(len(loaded[2]),1); self.assertIsNone(loaded[4]); self.assertTrue(loaded[6])

    def test_rename_only_and_delete_isolated(self):
        c=self.conn
        a=save_draft(c,'案A',self.rows,self.start,5)
        b=save_draft(c,'案B',self.rows,self.start,8)
        old=load_draft(c,a)
        tables={t:c.execute('SELECT * FROM '+t).fetchall() for t in ('production_orders','parts','procurements','bulk_procurement_settings')}
        rename_draft(c,a,'  改名  ')
        self.assertEqual(load_draft(c,a),('改名',*old[1:]))
        self.assertEqual(load_draft(c,b)[0],'案B')
        delete_draft(c,a)
        self.assertEqual([r[0] for r in list_drafts(c)],[b])
        for t,data in tables.items(): self.assertEqual(c.execute('SELECT * FROM '+t).fetchall(),data)
    def test_invalid_draft_management(self):
        c=self.conn; a=save_draft(c,'案',self.rows,self.start,5)
        with self.assertRaises(ValueError): rename_draft(c,a,'   ')
        with self.assertRaises(ValueError): rename_draft(c,a+100,'不明')
        with self.assertRaises(ValueError): delete_draft(c,a+100)
        self.assertEqual(load_draft(c,a)[0],'案')
