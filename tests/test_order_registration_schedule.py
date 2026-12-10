import unittest
import test_assembly_working_schedule as fixtures
from order_registration_schedule import preview_registration
from assembly_plan_expansion import AssemblyExpansionError
from assembly_schedule import preview_assembly_schedule

class RegistrationScheduleTests(unittest.TestCase):
    def setUp(self):
        f=fixtures.AssemblyWorkingScheduleTests(); f.setUp(); self.addCleanup(f.doCleanups); self.c=f.c
    def test_matches_existing_reverse_calculation(self):
        plan=preview_assembly_schedule(self.c,1,'2027-01-03')
        for row in plan:
            result=preview_registration(self.c,'M',row['process'],'2027-01-03',(0,0,0))
            self.assertEqual(result['assembly_finish_date'],row['due'])
            self.assertEqual(tuple(result[k] for k in ('parts_completion_date','parts_issue_start_date','parts_issue_end_date','assembly_start_date')),row['dates'])
    def test_shipping_and_witness_offsets(self):
        before=list(self.c.iterdump())
        r=preview_registration(self.c,'M','ID-002','2027-01-10',(1,1,1))
        self.assertEqual(r['shipping_date'],'2027-01-07')
        self.assertEqual(r['witness_date'],'2027-01-06')
        self.assertEqual(r['assembly_finish_date'],'2027-01-05')
        self.assertEqual(before,list(self.c.iterdump()))
    def test_nonfinal_milestones_not_set(self):
        r=preview_registration(self.c,'M','ID-001','2027-01-10',(0,0,0))
        self.assertNotIn('witness_date',r)
        self.assertNotIn('shipping_date',r)
    def test_missing_settings_or_invalid_selection(self):
        with self.assertRaises(AssemblyExpansionError): preview_registration(self.c,'M','No.1','2027-01-10',(0,0,0))
        self.c.execute('UPDATE assembly_process_masters SET collection_gap_days=NULL WHERE id=2')
        with self.assertRaises(AssemblyExpansionError): preview_registration(self.c,'M','ID-002','2027-01-10',(0,0,0))
