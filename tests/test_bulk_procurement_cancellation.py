"""Plan cancellation tests independent of business DB and demo seed."""
import sqlite3
import unittest
from test_db_fixture import make_test_db
from bulk_procurement_orders import (ensure_bulk_orders, preview_cancellation,
    cancel_bulk_order, list_bulk_orders, list_cancelled_orders, cancellation_details,
    supply_list_rows)
from bulk_procurement_candidates import unavailable_requirements


class CancellationTests(unittest.TestCase):
    def setUp(self):
        self.c = make_test_db(row_factory=sqlite3.Row)
        ensure_bulk_orders(self.c)
        with self.c:
            self.c.execute("""INSERT INTO bulk_procurement_orders
                (id,order_no,part_no,quantity,earliest_start,planned_start,planned_due,duration,minimum_quantity,route_json)
                VALUES(1,'BULK-000001','TEST-PART',2,'2026-12-01','2026-12-02','2026-12-18',2,1,'[]')""")
            self.c.execute("INSERT INTO bulk_procurement_demands VALUES(1,1,'2001','ID-001',2,'2026-12-18')")

    def tearDown(self): self.c.close()

    def cancel(self):
        cancel_bulk_order(self.c, 1, '再編成', preview_cancellation(self.c, 1))

    def test_cancel_preserves_sources_and_releases(self):
        c = self.c
        old = {t: c.execute('SELECT * FROM '+t).fetchall() for t in ('parts','production_orders','procurements','bulk_procurement_orders')}
        self.assertIn(1, unavailable_requirements(c))
        self.cancel()
        self.assertEqual(list_bulk_orders(c), [])
        self.assertNotIn(1, unavailable_requirements(c))
        self.assertEqual(list_cancelled_orders(c)[0][1], 'BULK-000001')
        self.assertEqual(cancellation_details(c,1)['demands'][0]['quantity'],2)
        for t, rows in old.items(): self.assertEqual(c.execute('SELECT * FROM '+t).fetchall(), rows)
        self.assertEqual(c.execute('PRAGMA foreign_key_check').fetchall(), [])
        self.assertEqual(supply_list_rows(c,[dict(id=1,production_no='2001',assembly_process='ID-001',part_no='TEST-PART')])[0]['id'],1)

    def test_independent_issue_stays_blocked(self):
        with self.c: self.c.execute("UPDATE procurements SET issue_date='2026-12-07' WHERE part_id=1")
        self.assertIn('1', preview_cancellation(self.c,1)['remaining_restrictions'])
        self.cancel()
        self.assertIn('個別手配',unavailable_requirements(self.c)[1])
        self.assertEqual(self.c.execute('SELECT issue_date FROM procurements WHERE part_id=1').fetchone()[0],'2026-12-07')

    def test_stale_preview(self):
        expected=preview_cancellation(self.c,1)
        with self.c: self.c.execute("UPDATE procurements SET issue_date='2026-12-07' WHERE part_id=1")
        with self.assertRaisesRegex(ValueError,'再確認'): cancel_bulk_order(self.c,1,'再編成',expected)
        self.assertEqual(len(list_bulk_orders(self.c)),1)
        self.assertEqual(list_cancelled_orders(self.c),[])

    def test_rollback(self):
        self.c.execute("CREATE TRIGGER fail_delete BEFORE DELETE ON bulk_procurement_demands BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(sqlite3.IntegrityError): self.cancel()
        self.assertEqual(len(list_bulk_orders(self.c)),1)
        self.assertEqual(list_cancelled_orders(self.c),[])
        self.assertIn(1,unavailable_requirements(self.c))

    def test_duplicate_cancel_and_number_reserved(self):
        self.cancel()
        with self.assertRaisesRegex(ValueError,'取消済み'): self.cancel()
        with self.assertRaises(sqlite3.IntegrityError), self.c:
            self.c.execute("UPDATE bulk_procurement_orders SET id=2 WHERE id=1")
        self.assertEqual(self.c.execute('SELECT MAX(id) FROM bulk_procurement_orders').fetchone()[0],1)

    def test_migration_idempotent(self):
        with self.c: self.c.execute('DROP TABLE bulk_procurement_cancellations')
        ensure_bulk_orders(self.c); ensure_bulk_orders(self.c)
        self.assertEqual(len(list_bulk_orders(self.c)),1)
        self.cancel(); ensure_bulk_orders(self.c)
        self.assertEqual(len(list_cancelled_orders(self.c)),1)

    def test_blank_reason(self):
        with self.assertRaises(ValueError): cancel_bulk_order(self.c,1,' ',preview_cancellation(self.c,1))
        self.assertEqual(len(list_bulk_orders(self.c)),1)
