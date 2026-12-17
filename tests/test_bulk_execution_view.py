import unittest
import test_work_order_issue as issue_fixture
from work_order_sources import SourceKey
from bulk_execution_view import bulk_execution_index, bulk_execution_text
from work_order_quantities import create_work_order_quantity_tables
from work_order_handoffs import create_work_order_handoff_tables
from work_order_deliveries import create_work_order_delivery_tables, register_delivery
from progress_direct_completion import complete_unstarted_operation

class BulkExecutionViewTests(unittest.TestCase):
    def setUp(self):
        self.f=issue_fixture.IssueTests('test_four_types')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.c=self.f.c
        for create in (create_work_order_quantity_tables,create_work_order_handoff_tables,create_work_order_delivery_tables):
            create(self.c)

    def test_plan_only_and_normal_instruction(self):
        self.assertEqual(bulk_execution_index(self.c),{})
        self.assertIn('製作指示なし',bulk_execution_text('BULK',6,[]))
        wid=self.f.issue(SourceKey('bulk',1))
        before=list(self.c.iterdump())
        entries=bulk_execution_index(self.c)[1]
        self.assertEqual(len(entries),1)
        self.assertEqual((entries[0].work_order_id,entries[0].planned,entries[0].delivered),(wid,6,0))
        self.assertIn('製番別引当は組立実績で確認',bulk_execution_text('BULK',6,entries))
        self.assertEqual(before,list(self.c.iterdump()))

    def test_additional_is_not_normal_supply(self):
        addition=self.f.f.add_bulk()
        self.f.issue(SourceKey('bulk_additional',addition))
        self.assertEqual(bulk_execution_index(self.c),{})

    def test_partial_delivery_and_bad_quantity(self):
        wid=self.f.issue(SourceKey('bulk',1))
        oid=self.c.execute('SELECT id FROM mes_work_order_operations WHERE work_order_id=?',(wid,)).fetchone()[0]
        complete_unstarted_operation(self.c,oid,'2026-12-15',('2026-12-15',6,5,1,0))
        register_delivery(self.c,wid,'2026-12-15',3)
        entry=bulk_execution_index(self.c)[1][0]
        self.assertEqual((entry.good,entry.delivered,entry.remaining,entry.defective_events),(5,3,3,1))
        self.assertIn('納品残 3個',bulk_execution_text('BULK',6,[entry]))

    def test_soft_deleted_delivery_is_not_counted(self):
        from work_order_deliveries import delete_delivery
        wid=self.f.issue(SourceKey('bulk',1))
        oid=self.c.execute('SELECT id FROM mes_work_order_operations WHERE work_order_id=?',(wid,)).fetchone()[0]
        complete_unstarted_operation(self.c,oid,'2026-12-15',('2026-12-15',6,6,0,0))
        rid=register_delivery(self.c,wid,'2026-12-15',2)
        delete_delivery(self.c,rid)
        self.assertEqual(bulk_execution_index(self.c)[1][0].delivered,0)
