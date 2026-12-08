import sqlite3
import unittest
from test_db_fixture import make_test_db
from procurement_conflicts import check_individual_progress, check_part_progress_for_removal, ProcurementConflict
from procurement_expansion import preview_expansion, apply_expansion, ExpansionError
from bom_import import upsert_bom_rows

class ProtectionTests(unittest.TestCase):
    def setUp(self):
        self.c = make_test_db(row_factory=sqlite3.Row)
        self.addCleanup(self.c.close)
        self.c.execute("UPDATE procurements SET status='発注済',vendor='A',issue_date='2026-12-01' WHERE part_id=1")
        self.c.commit()
    def old(self):
        return self.c.execute('SELECT * FROM procurements WHERE part_id=1').fetchone()
    def test_reset(self):
        with self.assertRaises(ProcurementConflict): check_individual_progress(self.c, {'status':'未手配'}, self.old())
    def test_clear_issue(self):
        with self.assertRaises(ProcurementConflict): check_individual_progress(self.c, {'issue_date':None}, self.old())
    def test_vendor_change(self):
        with self.assertRaises(ProcurementConflict): check_individual_progress(self.c, {'vendor':'B'}, self.old())
    def test_move(self):
        with self.assertRaises(ProcurementConflict): check_individual_progress(self.c, {'part_id':2}, self.old())
    def test_forward_and_notes(self):
        check_individual_progress(self.c, {'status':'納入済','notes':'確認','actual_received_date':'2026-12-03'}, self.old())
    def test_backward(self):
        old=dict(self.old(),status='入庫済')
        with self.assertRaises(ProcurementConflict): check_individual_progress(self.c, {'status':'発注済'},old)
    def test_force(self):
        before=tuple(self.old()); r=preview_expansion(self.c,None,force=True,part_id=1)[0]
        self.assertIsNone(r['action']); self.assertIn('発行日',r['reason'])
        with self.assertRaises(ExpansionError): apply_expansion(self.c,[r])
        self.assertEqual(tuple(self.old()),before)
    def test_removal(self):
        with self.assertRaises(ProcurementConflict): check_part_progress_for_removal(self.c,1)
        check_part_progress_for_removal(self.c,2)
    def test_bom_mixed_and_move(self):
        self.c.execute('CREATE TABLE import_history(imported_at TEXT, source_file TEXT,row_count INTEGER,notes TEXT)'); self.c.commit()
        before=tuple(self.old()); rows=[dict(production_no='2001',assembly_process=a,part_no=p,quantity=8) for a,p in [('ID-001','TEST-PART'),('ID-002','TEST-PART'),('ID-002','NEW')]]
        count,errors=upsert_bom_rows(self.c,rows,'test.csv',lambda x:x,lambda x:x or None,('未手配','発注済'))
        self.assertEqual((count,len(errors)),(1,2)); self.assertEqual(tuple(self.old()),before)
        self.assertEqual(tuple(self.c.execute('SELECT production_order_id,quantity FROM parts WHERE id=1').fetchone()),(1,2))

    def test_unissued_move_blocked(self):
        old=dict(self.old(),status='未手配',issue_date=None,actual_received_date=None,requested_due_date=None,response_due_date=None)
        with self.assertRaisesRegex(ProcurementConflict,'対象部品'):
            check_individual_progress(self.c, {'part_id':2}, old)
    def test_unissued_same_part_edit_allowed(self):
        old=dict(self.old(),status='未手配',issue_date=None,actual_received_date=None,requested_due_date=None,response_due_date=None)
        check_individual_progress(self.c, {'part_id':1,'notes':'変更','vendor':'B'}, old)
    def test_new_part_selection_allowed(self):
        check_individual_progress(self.c, {'part_id':2,'status':'未手配'})
