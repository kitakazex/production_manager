import sqlite3
import unittest
from datetime import date
from procurement_schedule import (prepare_procurement_schedule, apply_procurement_schedule,
    preview_production_procurement, apply_production_procurement, ProcurementScheduleError)
from working_calendar_store import ensure_calendar_tables, set_period, import_holidays

class ProcurementWorkingScheduleTests(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(':memory:')
        self.addCleanup(self.c.close)
        self.c.executescript('''
        CREATE TABLE production_orders(id INTEGER PRIMARY KEY, production_no TEXT, assembly_process TEXT, parts_completion_date TEXT);
        CREATE TABLE parts(id INTEGER PRIMARY KEY, production_order_id INTEGER, part_no TEXT, part_name TEXT);
        CREATE TABLE route_masters(id INTEGER PRIMARY KEY, part_no TEXT, route_name TEXT);
        CREATE TABLE route_master_steps(id INTEGER PRIMARY KEY, route_master_id INTEGER, process_order INTEGER, procurement_type TEXT, processing_details TEXT, vendor TEXT, lead_time_days INTEGER);
        CREATE TABLE procurements(id INTEGER PRIMARY KEY, part_id INTEGER, process_order INTEGER, procurement_type TEXT, processing_details TEXT, vendor TEXT, due_date TEXT, status TEXT, planned_start_date TEXT, actual_received_date TEXT, requested_due_date TEXT, response_due_date TEXT, updated_at TEXT);
        INSERT INTO production_orders VALUES(1,'A','assembly','2026-12-07');
        INSERT INTO parts VALUES(1,1,'P','part'),(2,1,'Q','no master');
        INSERT INTO route_masters VALUES(1,'P','standard');
        INSERT INTO route_master_steps VALUES(1,1,10,'加工','first','',3),(2,1,20,'加工','last','',1);
        INSERT INTO procurements(id,part_id,process_order,procurement_type,processing_details,vendor,status,requested_due_date,response_due_date) VALUES(1,1,10,'加工','first','','未手配','2026-12-03','2026-12-04'),(2,1,20,'加工','last','','未手配',NULL,NULL);
        ''')
        ensure_calendar_tables(self.c)
    def preview(self):
        return prepare_procurement_schedule(self.c,1,1)
    def test_readonly_and_strict_prior(self):
        before=list(self.c.iterdump()); context,plan,_=self.preview()
        self.assertEqual(context[3],'2026-12-07')
        self.assertEqual([r[6:8] for r in plan],[('2026-12-01','2026-12-03'),('2026-12-04','2026-12-04')])
        self.assertEqual(before,list(self.c.iterdump()))
    def test_holiday_and_override(self):
        import_holidays(self.c,{'2026-12-04':'test'})
        self.assertEqual(self.preview()[1][-1][7],'2026-12-03')
        set_period(self.c,date(2026,12,5),date(2026,12,5),True)
        self.assertEqual(self.preview()[1][-1][7],'2026-12-05')
    def test_year_end(self):
        self.c.execute("UPDATE production_orders SET parts_completion_date='2027-01-04'"); self.c.commit()
        set_period(self.c,date(2026,12,29),date(2027,1,3),False)
        self.assertEqual([r[6:8] for r in self.preview()[1]],[('2026-12-23','2026-12-25'),('2026-12-28','2026-12-28')])
    def test_batch_partial_and_preservation(self):
        results=preview_production_procurement(self.c,'A')
        self.assertEqual([r['status'] for r in results],['計算成功','計算不可'])
        self.assertEqual(apply_production_procurement(self.c,[results[0]]),(1,2))
        self.assertEqual(self.c.execute('SELECT requested_due_date,response_due_date FROM procurements WHERE id=1').fetchone(),('2026-12-03','2026-12-04'))
        self.assertEqual(self.c.execute('SELECT parts_completion_date FROM production_orders').fetchone()[0],'2026-12-07')
    def test_stale_preview(self):
        expected=self.preview(); set_period(self.c,date(2026,12,4),date(2026,12,4),False)
        before=list(self.c.iterdump())
        with self.assertRaises(ProcurementScheduleError): apply_procurement_schedule(self.c,1,1,expected)
        self.assertEqual(before,list(self.c.iterdump()))
    def test_protected_operation_rollback(self):
        self.c.execute("UPDATE procurements SET status='発注済' WHERE id=2"); self.c.commit()
        expected=self.preview(); before=list(self.c.iterdump())
        with self.assertRaises(ProcurementScheduleError): apply_procurement_schedule(self.c,1,1,expected)
        self.assertEqual(before,list(self.c.iterdump()))
    def test_missing_collection(self):
        self.c.execute('UPDATE production_orders SET parts_completion_date=NULL'); self.c.commit()
        with self.assertRaises(ProcurementScheduleError): self.preview()

    def test_changed_vendor(self):
        self.c.execute("UPDATE procurements SET vendor='B' WHERE id=1"); self.c.commit()
        expected=self.preview(); self.assertEqual(expected[1][0][3],'B')
        apply_procurement_schedule(self.c,1,1,expected)
        self.assertEqual(self.c.execute('SELECT vendor FROM procurements WHERE id=1').fetchone()[0],'B')
    def test_changed_processing_remains_protected(self):
        self.c.execute("UPDATE procurements SET processing_details='different' WHERE id=1"); self.c.commit()
        with self.assertRaises(ProcurementScheduleError): self.preview()
