import sqlite3
import unittest
from datetime import date
from test_db_fixture import make_test_db
from seed_bulk_demo import seed, COMMON
from procurement_requirements import search_requirements
from bulk_procurement_candidates import save_draft, delete_draft, save_minimum, unavailable_requirements
from bulk_procurement_orders import ensure_bulk_orders, preview_registration, register_bulk_order, list_bulk_orders, order_details, supply_list_rows

class BulkOrderTests(unittest.TestCase):
    def setUp(self):
        self.c=make_test_db(row_factory=sqlite3.Row)
        seed(self.c); ensure_bulk_orders(self.c)
        self.rows=search_requirements(self.c,part=COMMON)[:2]; self.day=date(2026,12,7)
    def tearDown(self): self.c.close()
    def preview(self,rows=None,n=5):
        return preview_registration(self.c,self.rows if rows is None else rows,self.day,n,'12月案')
    def register(self,expected=None):
        return register_bulk_order(self.c,self.rows,self.day,5,'12月案',self.preview() if expected is None else expected)
    def test_registration_and_independence(self):
        c=self.c
        draft=save_draft(c,'12月案',self.rows,self.day,5)
        old={t:c.execute('SELECT * FROM '+t).fetchall() for t in ('production_orders','parts','procurements')}
        p=self.preview(); self.assertEqual((p['quantity'],p['planned_start'],p['planned_due']),(30,'2026-12-14','2026-12-18'))
        self.assertEqual(self.register(p),'BULK-000001')
        order=list_bulk_orders(c)[0]; self.assertEqual(order[1:7],('BULK-000001',COMMON,30,'2026-12-14','2026-12-18',5))
        demands,route=order_details(c,order[0]); self.assertEqual([r[2] for r in demands],[10,20]); self.assertEqual(len(route[2]),2)
        delete_draft(c,draft); self.assertEqual(len(list_bulk_orders(c)),1)
        for t,rows in old.items(): self.assertEqual(c.execute('SELECT * FROM '+t).fetchall(),rows)
        self.assertEqual(c.execute('PRAGMA foreign_key_check').fetchall(),[])
    def test_duplicate_and_reference(self):
        self.register()
        with self.assertRaisesRegex(ValueError,'登録済み'): self.register()
        with self.assertRaises(sqlite3.IntegrityError):
            with self.c: self.c.execute('DELETE FROM parts WHERE id=?',(self.rows[0][0],))
        self.assertEqual(len(list_bulk_orders(self.c)),1)
    def test_conditions_and_stale_confirmation(self):
        p=self.preview()
        with self.assertRaisesRegex(ValueError,'日数不足'): self.preview(n=30)
        save_minimum(self.c,COMMON,31)
        with self.assertRaisesRegex(ValueError,'最小個数未満'): self.register(p)
        save_minimum(self.c,COMMON,29)
        with self.assertRaisesRegex(ValueError,'変更'): self.register(p)
        self.assertEqual(list_bulk_orders(self.c),[])
    def test_individual_issue_blocks(self):
        with self.c: self.c.execute("UPDATE procurements SET issue_date='2026-12-07' WHERE part_id=?",(self.rows[0][0],))
        with self.assertRaisesRegex(ValueError,'個別手配'): self.preview()
        self.assertEqual(list_bulk_orders(self.c),[])
    def test_atomic_rollback(self):
        p=self.preview()
        with self.c: self.c.execute("CREATE TRIGGER test_fail BEFORE INSERT ON bulk_procurement_demands BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(sqlite3.IntegrityError): self.register(p)
        self.assertEqual(list_bulk_orders(self.c),[])
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM bulk_procurement_demands').fetchone()[0],0)

    def test_supply_list_replaces_only_covered_parts(self):
        parts=self.c.execute("SELECT p.*, o.production_no,o.assembly_process FROM parts p JOIN production_orders o ON o.id=p.production_order_id").fetchall()
        self.assertEqual(len(supply_list_rows(self.c,parts)),len(parts))
        self.register()
        view=supply_list_rows(self.c,parts)
        covered={r[0] for r in self.rows}
        self.assertEqual({r['id'] for r in view if r['id']>0},{r['id'] for r in parts}-covered)
        bulk=[r for r in view if r['id']<0]
        self.assertEqual(len(bulk),1)
        self.assertEqual((bulk[0]['production_no'],bulk[0]['quantity'],bulk[0]['part_no']),('BULK-000001',30,COMMON))
        self.assertEqual(len(search_requirements(self.c,part=COMMON)),5)
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM parts').fetchone()[0],len(parts))

    def test_candidate_status_after_registration(self):
        rows=search_requirements(self.c,part=COMMON)
        self.assertFalse(any(r[0] in unavailable_requirements(self.c) for r in rows))
        self.register()
        blocked=unavailable_requirements(self.c)
        self.assertEqual({r[0]:blocked[r[0]] for r in rows if r[0] in blocked},
                         {r[0]:'まとめ手配登録済み：BULK-000001' for r in self.rows})
        remaining=[r for r in rows if r[0] not in blocked]
        self.assertEqual(len(remaining),3)
        p=self.preview(remaining)
        self.assertEqual(register_bulk_order(self.c,remaining,self.day,5,'12月案',p),'BULK-000002')
        self.assertTrue(all(r[0] in unavailable_requirements(self.c) for r in rows))
        self.assertEqual(len(list_bulk_orders(self.c)),2)

    def test_candidate_status_individual_issue(self):
        pid=self.rows[0][0]
        with self.c: self.c.execute("UPDATE procurements SET issue_date='2026-12-07' WHERE part_id=?",(pid,))
        self.assertIn('個別手配',unavailable_requirements(self.c)[pid])
        self.assertNotIn(self.rows[1][0],unavailable_requirements(self.c))
        with self.assertRaisesRegex(ValueError,'個別手配'): self.preview()
