import sqlite3
import unittest
from test_db_fixture import make_test_db
from additional_procurement import register_additional_procurement
from additional_procurement_view import additional_quantities, additional_detail, additional_label
from bulk_procurement_orders import ensure_bulk_orders, supply_list_rows, preview_registration, register_bulk_order
from procurement_requirements import search_requirements, load_requirement_schedules, summarize_requirement_schedule
from seed_bulk_demo import seed, COMMON
from working_calendar import WorkingCalendar
from datetime import date

class ViewTests(unittest.TestCase):
    def setUp(self):
        self.c=make_test_db(row_factory=sqlite3.Row)
        self.addCleanup(self.c.close)
    def add(self, pid=1, qty=3, ids=(1,)):
        return register_additional_procurement(self.c, part_id=pid, quantity=qty, reason='部品紛失', proposer='A', approver='B', remarks='貸出', source_step_ids=ids)
    def test_route_quantity_counted_once(self):
        i=self.c.execute("INSERT INTO procurements(part_id,process_order,created_at,updated_at) VALUES(1,20,'t','t')").lastrowid
        self.c.commit(); self.add(ids=(1,i)); self.add(qty=2)
        self.assertEqual(additional_quantities(self.c),{1:5})
        self.assertEqual(self.c.execute('SELECT quantity FROM parts WHERE id=1').fetchone()[0],2)
    def test_inconsistent_route_not_summed(self):
        i=self.c.execute("INSERT INTO procurements(part_id,process_order,created_at,updated_at) VALUES(1,20,'t','t')").lastrowid
        self.c.commit(); self.add(ids=(1,i))
        self.c.execute('UPDATE procurements SET additional_quantity=4 WHERE is_additional=1 AND process_order=20')
        self.assertEqual(additional_quantities(self.c),{1:None})
    def test_detail(self):
        self.add(); row=self.c.execute('SELECT * FROM procurements WHERE is_additional=1').fetchone()
        self.assertIn('理由：部品紛失\n起案者：A\n承認者：B\n備考：貸出',additional_detail(row))
    def test_label_hides_internal_id(self):
        self.add(); row=self.c.execute('SELECT * FROM procurements WHERE is_additional=1').fetchone()
        self.assertEqual(additional_label(row), '追加 / 3個')
        self.assertIn(f'内部識別ID：{row["route_id"]}', additional_detail(row))
    def test_covered_part_visible_for_extra(self):
        seed(self.c); ensure_bulk_orders(self.c)
        rows=search_requirements(self.c,part=COMMON)[:2]; day=date(2026,12,7)
        preview=preview_registration(self.c,rows,day,5,'案'); register_bulk_order(self.c,rows,day,5,'案',preview)
        pid=rows[0][0]; sid=self.c.execute('SELECT id FROM procurements WHERE part_id=?',(pid,)).fetchone()[0]
        self.add(pid=pid,ids=(sid,))
        parts=self.c.execute('SELECT p.*,o.production_no,o.assembly_process FROM parts p JOIN production_orders o ON o.id=p.production_order_id').fetchall()
        view=supply_list_rows(self.c,parts); r=next(r for r in view if r['id']==pid)
        self.assertTrue(r['bulk_covered']); self.assertEqual(r['additional_quantity'],3)
        self.assertNotIn(rows[1][0], [r['id'] for r in view]); self.assertEqual(sum(r['quantity'] for r in view if r['id']<0),30)
    def test_parallel_schedule_not_summed(self):
        self.c.execute("UPDATE procurements SET planned_start_date='2026-12-07',due_date='2026-12-07' WHERE id=1"); self.c.commit()
        self.add(); steps=load_requirement_schedules(self.c,[1])[1]
        self.assertEqual([s[6] for s in steps],[0,1])
        from working_calendar_store import ensure_calendar_tables
        ensure_calendar_tables(self.c)
        cal=WorkingCalendar.load(self.c)
        self.assertEqual(summarize_requirement_schedule(steps,'2026-12-10',cal),summarize_requirement_schedule(steps[:1],'2026-12-10',cal))
