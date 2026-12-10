import sqlite3
import unittest
from datetime import datetime
from test_db_fixture import make_test_db
from test_additional_procurement_schema import database_class
from additional_procurement import register_additional_procurement
from procurement_conflicts import (check_additional_progress, check_individual_progress,
                                   ProcurementConflict, protection_reasons)

class EditTests(unittest.TestCase):
    def setUp(self):
        self.c = make_test_db(row_factory=sqlite3.Row)
        self.addCleanup(self.c.close)
        cls = database_class()
        cls.save_procurement.__globals__.update(datetime=datetime, check_additional_progress=check_additional_progress,
            check_individual_progress=check_individual_progress, ProcurementConflict=ProcurementConflict,
            protection_reasons=protection_reasons)
        self.db = cls.__new__(cls); self.db.conn = self.c
        self.ids = []
        for qty in (3, 2):
            route = register_additional_procurement(self.c, part_id=1, quantity=qty, reason='部品紛失',
                proposer='A', approver='B', source_step_ids=[1])
            self.ids.append(self.c.execute('SELECT id FROM procurements WHERE route_id=?',(route,)).fetchone()[0])
    def row(self, i):
        return dict(self.db.get_procurement(i))
    def save(self, **changes):
        i=self.ids[0]; data=self.row(i); data.update(changes)
        self.db.save_procurement(data,i)
    def test_selected_only(self):
        before=[self.row(i) for i in (1,self.ids[1])]
        self.save(vendor='NEW',due_date='2026-12-20',planned_start_date='2026-12-17',status='発注済')
        self.assertEqual(before,[self.row(i) for i in (1,self.ids[1])])
        self.assertEqual(self.row(self.ids[0])['due_date'],'2026-12-20')
        self.assertEqual(self.row(self.ids[0])['additional_quantity'],3)
    def test_bulk_covered(self):
        self.c.executescript("CREATE TABLE bulk_procurement_orders(id INTEGER,order_no TEXT); INSERT INTO bulk_procurement_orders VALUES(1,'BULK-1'); CREATE TABLE bulk_procurement_demands(part_id INTEGER,bulk_order_id INTEGER); INSERT INTO bulk_procurement_demands VALUES(1,1);")
        self.save(status='発注済'); self.assertEqual(self.row(self.ids[0])['status'],'発注済')
        d=self.row(1); d['status']='発注済'
        with self.assertRaises(ProcurementConflict): self.db.save_procurement(d,1)
    def test_identity(self):
        for k,v in [('part_id',2),('route_id',999),('is_additional',0),('additional_quantity',100),('reason','変更'),('approver','C')]:
            with self.subTest(k=k),self.assertRaises(ProcurementConflict): self.save(**{k:v})
    def test_progress_protection(self):
        self.save(status='発注済',issue_date='2026-12-10',vendor='A')
        for changes in ({'vendor':'B'},{'status':'未手配'},{'issue_date':None}):
            with self.assertRaises(ProcurementConflict): self.save(**changes)
        self.save(status='納入済',notes='確認'); self.assertEqual(self.row(self.ids[0])['status'],'納入済')
    def test_duplicate_in_same_route(self):
        r=self.row(self.ids[0]); self.c.execute('INSERT INTO procurements(part_id,process_order,created_at,updated_at,is_additional,route_id,additional_quantity,reason,proposer,approver) VALUES(1,20,\'t\',\'t\',1,?,3,\'部品紛失\',\'A\',\'B\')',(r['route_id'],)); self.c.commit()
        with self.assertRaises(sqlite3.IntegrityError): self.save(process_order=20)
        self.assertEqual(self.row(self.ids[0]),r)
    def test_delete_still_protected(self):
        with self.assertRaises(ProcurementConflict): self.db.delete_procurement(self.ids[0])
