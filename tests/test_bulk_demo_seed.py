import sqlite3
import unittest
from test_db_fixture import make_test_db
from datetime import date
from seed_bulk_demo import seed, COMMON
from procurement_requirements import search_requirements, load_standard_lead_times
from bulk_procurement_candidates import evaluate
from working_calendar import WorkingCalendar

class DemoSeedTests(unittest.TestCase):
    def setUp(self):
        self.conn=make_test_db()
    def tearDown(self): self.conn.close()
    def test_additive_and_repeat(self):
        c=self.conn
        old={t:c.execute(f'SELECT * FROM {t} ORDER BY id').fetchall() for t in ('production_orders','parts','procurements','route_masters','route_master_steps','assembly_process_masters')}
        self.assertTrue(seed(c)); self.assertFalse(seed(c))
        for t,rows in old.items(): self.assertEqual(c.execute(f'SELECT * FROM {t} ORDER BY id').fetchall()[:len(rows)],rows)
        self.assertEqual(len(search_requirements(c,part=COMMON)),5)
        self.assertEqual(c.execute('PRAGMA foreign_key_check').fetchall(),[])
    def test_candidate_cases(self):
        c=self.conn; seed(c); r=search_requirements(c,part=COMMON); cal=WorkingCalendar.load(c)
        self.assertEqual(load_standard_lead_times(c,[COMMON])[COMMON][0],4)
        self.assertTrue(evaluate(r[:2],30,date(2026,12,7),5,cal)[4].startswith('まとめ手配候補'))
        self.assertIn('日数不足',evaluate(r[:2],30,date(2026,12,17),5,cal)[4])
        self.assertIn('最小個数未満',evaluate([r[2],r[4]],30,date(2026,12,7),5,cal)[4])
    def test_collision(self):
        c=self.conn; c.execute("UPDATE parts SET part_no=? WHERE id=(SELECT min(id) FROM parts)",(COMMON,)); c.commit()
        before=c.execute('SELECT * FROM production_orders').fetchall()
        with self.assertRaises(ValueError): seed(c)
        self.assertEqual(c.execute('SELECT * FROM production_orders').fetchall(),before)
