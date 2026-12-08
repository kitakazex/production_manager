"""Edit tests with a deterministic calendar double; no business DB."""
import json
import sqlite3
import sys
import unittest
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch
from test_db_fixture import make_test_db
from bulk_procurement_candidates import ensure_candidate_settings, save_minimum, unavailable_requirements
from bulk_procurement_orders import (ensure_bulk_orders, preview_registration, register_bulk_order,
    edit_snapshot, preview_edit, edit_bulk_order, list_edits, preview_cancellation, cancel_bulk_order)
from procurement_requirements import search_requirements

class CalendarDouble:
    @classmethod
    def load(cls, conn): return cls()
    def previous_working_day(self, day): return day-timedelta(days=1)
    def count_working_days(self, a,b): return (b-a).days+1
    def backward_schedule(self, due,n): return (due-timedelta(days=n-1),due)

class EditTests(unittest.TestCase):
    def setUp(self):
        self.c=make_test_db(row_factory=sqlite3.Row); self.addCleanup(self.c.close)
        calendar=patch.dict(sys.modules,{'working_calendar':SimpleNamespace(WorkingCalendar=CalendarDouble)})
        calendar.start(); self.addCleanup(calendar.stop)
        c=self.c; ensure_bulk_orders(c); ensure_candidate_settings(c); save_minimum(c,'TEST-PART',1)
        with c:
            for i in (4,5,6):
                c.execute("INSERT INTO production_orders(id,series,production_no,assembly_process,parts_completion_date,created_at,updated_at) VALUES(?,'TEST',?,'A',?,'2026-01-01','2026-01-01')",(i,str(i),'2026-12-'+str(20+i)))
                c.execute("INSERT INTO parts(id,production_order_id,part_no,quantity,created_at,updated_at) VALUES(?,?,'TEST-PART',?,'2026-01-01','2026-01-01')",(i,i,i))
        self.day=date(2026,12,7); self.rows={r[0]:r for r in search_requirements(c)}
        rows=self.pick(1,4); p=preview_registration(c,rows,self.day,3)
        register_bulk_order(c,rows,self.day,3,'',p)
    def pick(self,*ids): return [self.rows[i] for i in ids]
    def preview(self,rows): return preview_edit(self.c,1,rows,self.day,4,edit_snapshot(self.c,1))
    def edit(self,rows,expected=None): return edit_bulk_order(self.c,1,rows,self.day,4,'再編成',expected if expected is not None else self.preview(rows))
    def test_replace_and_preserve(self):
        c=self.c; old={t:c.execute('SELECT * FROM '+t).fetchall() for t in ('parts','production_orders','procurements')}
        self.assertEqual(self.edit(self.pick(1,5)),'BULK-000001')
        self.assertNotIn(4,unavailable_requirements(c)); self.assertIn(5,unavailable_requirements(c))
        self.assertEqual(c.execute('SELECT quantity FROM bulk_procurement_orders').fetchone()[0],7)
        h=list_edits(c)[0]; self.assertEqual(json.loads(h[4])['order']['quantity'],6); self.assertEqual(json.loads(h[5])['order']['quantity'],7)
        for t,rows in old.items(): self.assertEqual(c.execute('SELECT * FROM '+t).fetchall(),rows)
        self.assertEqual(c.execute('PRAGMA foreign_key_check').fetchall(),[])
    def test_preview_no_write(self):
        before=edit_snapshot(self.c,1); self.preview(self.pick(1,5)); self.assertEqual(before,edit_snapshot(self.c,1)); self.assertEqual(list_edits(self.c),[])
    def test_other_order_blocked(self):
        rows=self.pick(5,6); p=preview_registration(self.c,rows,self.day,3); register_bulk_order(self.c,rows,self.day,3,'',p)
        with self.assertRaisesRegex(ValueError,'登録済み'): self.preview(self.pick(1,5))
    def test_independent_issue_and_release(self):
        with self.c: self.c.execute("UPDATE procurements SET issue_date='2026-12-08' WHERE part_id=1")
        with self.assertRaisesRegex(ValueError,'個別手配'): self.preview(self.pick(1,5))
        self.edit(self.pick(4,5)); self.assertIn(1,unavailable_requirements(self.c))
        self.assertEqual(self.c.execute('SELECT issue_date FROM procurements WHERE part_id=1').fetchone()[0],'2026-12-08')
    def test_stale_revision(self):
        p=self.preview(self.pick(1,5)); self.edit(self.pick(1,6))
        with self.assertRaises(ValueError): self.edit(self.pick(1,5),p)
        self.assertEqual(len(list_edits(self.c)),1)
    def test_rollback(self):
        p=self.preview(self.pick(1,5)); before=edit_snapshot(self.c,1)
        self.c.execute("CREATE TRIGGER fail_edit BEFORE INSERT ON bulk_procurement_edits BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(sqlite3.IntegrityError): self.edit(self.pick(1,5),p)
        self.assertEqual(before,edit_snapshot(self.c,1)); self.assertEqual(list_edits(self.c),[])
    def test_invalid_and_cancelled(self):
        with self.assertRaises(ValueError): self.preview(self.pick(1))
        cancel_bulk_order(self.c,1,'取消',preview_cancellation(self.c,1))
        with self.assertRaises(ValueError): self.preview(self.pick(1,5))
    def test_migration(self):
        with self.c: self.c.execute('DROP TABLE bulk_procurement_edits')
        ensure_bulk_orders(self.c); ensure_bulk_orders(self.c); self.edit(self.pick(1,5)); self.assertEqual(len(list_edits(self.c)),1)
    def test_stale_minimum(self):
        p=self.preview(self.pick(1,5)); save_minimum(self.c,'TEST-PART',2)
        with self.assertRaises(ValueError): self.edit(self.pick(1,5),p)
