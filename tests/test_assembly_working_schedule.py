import sqlite3
import unittest
from datetime import date
from assembly_schedule import preview_assembly_schedule, apply_assembly_schedule
from assembly_plan_expansion import AssemblyExpansionError
from working_calendar_store import ensure_calendar_tables, set_period, import_holidays

class AssemblyWorkingScheduleTests(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(':memory:')
        self.addCleanup(self.c.close)
        self.c.row_factory = sqlite3.Row
        self.c.executescript('''
        CREATE TABLE production_orders(id INTEGER PRIMARY KEY, production_no TEXT, series TEXT, assembly_process TEXT, due_date TEXT, assembly_finish_date TEXT, parts_completion_date TEXT, parts_issue_start_date TEXT, parts_issue_end_date TEXT, assembly_start_date TEXT, updated_at TEXT);
        CREATE TABLE assembly_process_masters(id INTEGER PRIMARY KEY, series TEXT, process_order INTEGER, process_name TEXT, lead_time_days INTEGER, collection_gap_days INTEGER, issue_lead_days INTEGER, assembly_gap_days INTEGER, updated_at TEXT);
        CREATE TABLE assembly_plan_master_links(production_order_id INTEGER, master_id INTEGER);
        INSERT INTO production_orders(id,production_no,series,assembly_process,due_date) VALUES(1,'A','M','ID-001','2027-01-10'),(2,'A','M','ID-002','2027-01-10');
        INSERT INTO assembly_process_masters VALUES(1,'M',10,'first',2,0,0,0,NULL),(2,'M',20,'last',3,1,2,1,NULL);
        INSERT INTO assembly_plan_master_links VALUES(1,1),(2,2);
        ''')
        ensure_calendar_tables(self.c)
        import_holidays(self.c,{'2027-01-01':'元日'})
        set_period(self.c,date(2026,12,29),date(2027,1,3),False)
        set_period(self.c,date(2026,12,26),date(2026,12,26),True)
        self.settings={1:(0,0,0),2:(1,2,1)}
    def preview(self):
        return preview_assembly_schedule(self.c,1,'2027-01-03',self.settings)
    def test_preview(self):
        before=list(self.c.iterdump())
        a,b=self.preview()
        self.assertEqual(b['due'],'2026-12-28')
        self.assertEqual(b['dates'],('2026-12-22','2026-12-23','2026-12-24','2026-12-25'))
        self.assertEqual(a['due'],'2026-12-24')
        self.assertEqual(a['dates'],('2026-12-23',)*4)
        self.assertEqual(before,list(self.c.iterdump()))
    def test_apply_preserves_customer_due(self):
        plan=self.preview()
        apply_assembly_schedule(self.c,1,'2027-01-03',self.settings,plan)
        self.assertEqual(self.c.execute('SELECT DISTINCT due_date FROM production_orders').fetchone()[0],'2027-01-10')
        self.assertEqual(self.c.execute('SELECT assembly_finish_date FROM production_orders WHERE id=2').fetchone()[0],'2026-12-28')
    def test_changed_calendar_rejects_stale_preview(self):
        plan=self.preview()
        set_period(self.c,date(2026,12,28),date(2026,12,28),False)
        before=list(self.c.iterdump())
        with self.assertRaises(AssemblyExpansionError):
            apply_assembly_schedule(self.c,1,'2027-01-03',self.settings,plan)
        self.assertEqual(before,list(self.c.iterdump()))
