import unittest
from unittest.mock import patch
import sqlite3
from datetime import date
import test_bulk_procurement_orders as fixture
import test_work_order_issue as issue_fixture
from additional_procurement import register_additional_procurement
from bulk_procurement_candidates import unavailable_requirements
from procurement_requirements import search_requirements
from work_order_issue import suggest_work_order_number
from work_order_sources import SourceKey,read_source

class AdditionalIsolationTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.BulkOrderTests('test_atomic_rollback')
        self.f.setUp()
        self.addCleanup(self.f.tearDown)
        self.addCleanup(self.f.doCleanups)
        self.c=self.f.c

    def test_issued_additional_does_not_block_normal_merge(self):
        pid=self.f.rows[0][0]
        normal_id=self.c.execute('SELECT id FROM procurements WHERE part_id=? AND is_additional=0 ORDER BY id LIMIT 1',(pid,)).fetchone()[0]
        rid=register_additional_procurement(self.c,part_id=pid,quantity=3,reason='加工不良',proposer='甲',approver='乙',source_step_ids=[normal_id])
        with self.c:
            self.c.execute("UPDATE procurements SET status='発注済',issue_date='2026-12-05' WHERE route_id=?",(rid,))
        before=[tuple(r) for r in self.c.execute('SELECT * FROM procurements WHERE route_id=? ORDER BY id',(rid,))]
        rows=[r for r in search_requirements(self.c) if r[0] in {x[0] for x in self.f.rows}]
        self.assertEqual(next(r for r in rows if r[0]==pid)[14],0)
        self.assertNotIn(pid,unavailable_requirements(self.c))
        preview=self.f.preview(rows)
        self.f.register(preview)
        after=[tuple(r) for r in self.c.execute('SELECT * FROM procurements WHERE route_id=? ORDER BY id',(rid,))]
        self.assertEqual(before,after)
        self.assertEqual(self.c.execute('SELECT quantity FROM bulk_procurement_orders').fetchone()[0],sum(r[7] for r in rows))
        self.assertEqual(sum(r['additional_quantity'] for r in read_source(self.c,SourceKey('individual_additional',pid,rid))['steps']),3)

    def test_normal_issued_still_blocks(self):
        pid=self.f.rows[0][0]
        with self.c: self.c.execute("UPDATE procurements SET status='発注済' WHERE part_id=? AND is_additional=0",(pid,))
        self.assertIn(pid,unavailable_requirements(self.c))

class NumberTests(unittest.TestCase):
    def setUp(self):
        self.f=issue_fixture.IssueTests('test_four_types');self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.c=self.f.c
    def test_suggest_unique_and_issue(self):
        first=suggest_work_order_number(self.c); second=suggest_work_order_number(self.c)
        self.assertRegex(first,r'^WO-[0-9A-F]{12}$')
        self.assertNotEqual(first,second)
        wid=self.f.issue(SourceKey('individual',2),first)
        self.assertEqual(self.c.execute('SELECT work_order_no FROM mes_work_orders WHERE id=?',(wid,)).fetchone()[0],first)
    def test_existing_collision_retries(self):
        class U:
            def __init__(self,h): self.hex=h
        with self.c:
            self.c.execute("INSERT INTO mes_work_orders(work_order_no,part_no,planned_quantity,created_at) VALUES('WO-AAAAAAAAAAAA','X',1,'t')")
        with patch('uuid.uuid4',side_effect=[U('a'*32),U('b'*32)]):
            self.assertEqual(suggest_work_order_number(self.c),'WO-BBBBBBBBBBBB')
