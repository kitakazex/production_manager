import sqlite3
import unittest
from test_db_fixture import make_test_db
from test_additional_procurement_schema import database_class
from procurement_conflicts import (check_individual_progress, check_additional_progress,
                                   ProcurementConflict)
from additional_procurement import register_additional_procurement


class DefinitionCorrectionTests(unittest.TestCase):
    def setUp(self):
        self.c = make_test_db(row_factory=sqlite3.Row)
        self.addCleanup(self.c.close)
        cls = database_class()
        cls.save_procurement.__globals__.update(check_individual_progress=check_individual_progress,
            check_additional_progress=check_additional_progress, ProcurementConflict=ProcurementConflict)
        self.db = cls.__new__(cls); self.db.conn = self.c
        self.c.execute("UPDATE procurements SET status='発注済', vendor='A', issue_date='2026-12-01', procurement_type='外注加工' WHERE id=1")
        self.c.commit()

    def save(self, pid=1, **changes):
        data = dict(self.db.get_procurement(pid))
        data.update(changes)
        self.db.save_procurement(data, pid)

    def correct(self, pid=1, **changes):
        self.save(pid, _confirm_definition_correction=True, **changes)

    def test_confirmed_edit_preserves_progress(self):
        before = dict(self.db.get_procurement(1)); other = dict(self.db.get_procurement(2))
        self.correct(procurement_type='社外製作', processing_details='切削', vendor='B')
        after = dict(self.db.get_procurement(1))
        self.assertEqual((after['procurement_type'], after['processing_details'], after['vendor']), ('社外製作','切削','B'))
        for k in before.keys() - {'procurement_type','processing_details','vendor','updated_at'}:
            self.assertEqual(before[k], after[k], k)
        self.assertEqual(other, dict(self.db.get_procurement(2)))

    def test_unconfirmed_edit_blocked(self):
        with self.assertRaises(ProcurementConflict): self.save(procurement_type='社外製作')

    def test_no_rollback_or_identity_change(self):
        for changes in ({'status':'未手配'}, {'issue_date':None}, {'process_order':30}, {'part_id':2}):
            with self.subTest(changes=changes), self.assertRaises(ProcurementConflict):
                self.correct(procurement_type='社外製作', **changes)

    def test_received_protected(self):
        for status, received in [('納入済',None), ('発注済','2026-12-02')]:
            self.c.execute('UPDATE procurements SET status=?,actual_received_date=? WHERE id=1',(status,received)); self.c.commit()
            with self.assertRaises(ProcurementConflict): self.correct(procurement_type='社外製作')

    def test_linked_route_protected(self):
        self.c.executescript('CREATE TABLE mes_work_order_sources(part_id INTEGER, route_id INTEGER); INSERT INTO mes_work_order_sources VALUES(1,0);')
        with self.assertRaises(ProcurementConflict): self.correct(procurement_type='社外製作')

    def test_linked_step_protected(self):
        self.c.executescript('CREATE TABLE mes_work_order_operation_sources(procurement_id INTEGER); INSERT INTO mes_work_order_operation_sources VALUES(1);')
        with self.assertRaises(ProcurementConflict): self.correct(procurement_type='社外製作')

    def test_additional_correction(self):
        route = register_additional_procurement(self.c, part_id=1, quantity=2, reason='部品紛失', proposer='A', approver='B', source_step_ids=[1])
        pid = self.c.execute('SELECT id FROM procurements WHERE route_id=?',(route,)).fetchone()[0]
        self.save(pid, status='発注済')
        self.correct(pid, procurement_type='社外製作')
        self.assertEqual(self.db.get_procurement(pid)['procurement_type'],'社外製作')
        self.assertEqual(self.db.get_procurement(pid)['additional_quantity'],2)
        self.assertEqual(self.db.get_procurement(1)['procurement_type'],'外注加工')

    def test_bulk_conflict_still_blocked(self):
        self.c.executescript("CREATE TABLE bulk_procurement_orders(id INTEGER,order_no TEXT); INSERT INTO bulk_procurement_orders VALUES(1,'BULK-1'); CREATE TABLE bulk_procurement_demands(part_id INTEGER,bulk_order_id INTEGER); INSERT INTO bulk_procurement_demands VALUES(1,1);")
        with self.assertRaises(ProcurementConflict): self.correct(procurement_type='社外製作')
