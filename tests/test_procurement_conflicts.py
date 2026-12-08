import sqlite3
import unittest
from test_db_fixture import make_test_db
from bulk_procurement_orders import ensure_bulk_orders, cancel_bulk_order, preview_cancellation
from procurement_conflicts import check_individual_progress, ProcurementConflict


class ConflictTests(unittest.TestCase):
    def setUp(self):
        self.c = make_test_db(row_factory=sqlite3.Row)
        self.addCleanup(self.c.close)
        ensure_bulk_orders(self.c)
        with self.c:
            self.c.execute("""INSERT INTO bulk_procurement_orders
                (id,order_no,part_no,quantity,earliest_start,planned_start,planned_due,duration,minimum_quantity,route_json)
                VALUES(1,'BULK-000001','TEST-PART',2,'2026-12-01','2026-12-02','2026-12-18',2,1,'[]')""")
            self.c.execute("INSERT INTO bulk_procurement_demands VALUES(1,1,'2001','ID-001',2,'2026-12-18')")

    def test_plan_allowed(self):
        check_individual_progress(self.c, dict(part_id=1,status='未手配',vendor='A',due_date='2026-12-01'))

    def test_each_progress_field(self):
        for field,value in [('status','発注済'),('issue_date','2026-12-01'),('actual_received_date','2026-12-01'),('requested_due_date','2026-12-01'),('response_due_date','2026-12-01')]:
            with self.subTest(field=field), self.assertRaisesRegex(ProcurementConflict,'BULK-000001'):
                check_individual_progress(self.c, dict(part_id=1, **{field:value}))

    def test_unrelated_part_allowed(self):
        check_individual_progress(self.c, dict(part_id=2,status='発注済'))

    def test_cancel_releases(self):
        cancel_bulk_order(self.c,1,'再編成',preview_cancellation(self.c,1))
        check_individual_progress(self.c,dict(part_id=1,status='発注済'))

    def test_existing_conflict_unchanged_notes_allowed(self):
        old=dict(part_id=1,status='発注済',vendor='A')
        check_individual_progress(self.c,dict(part_id=1,notes='確認中'),old)
        with self.assertRaises(ProcurementConflict):
            check_individual_progress(self.c,dict(part_id=1,vendor='B'),old)

    def test_move_existing_progress(self):
        with self.assertRaises(ProcurementConflict):
            check_individual_progress(self.c,dict(part_id=1),dict(part_id=2,status='発注済'))

    def test_no_bulk_table(self):
        with sqlite3.connect(':memory:') as c:
            check_individual_progress(c,dict(part_id=1,status='発注済'))
