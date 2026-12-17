import unittest
from datetime import date
import test_progress_attention as fixture
from progress_attention_context import investigation_text

class InvestigationTests(unittest.TestCase):
    def setUp(self):
        fixture.AttentionTests.setUp(self)
        self.c.execute('ALTER TABLE procurements ADD COLUMN processing_details TEXT')
    def text(self, pid=1):
        return investigation_text(self.c, pid, self.today)
    def test_normal_and_unlinked(self):
        self.assertIsNone(self.text())
        self.assertIsNone(self.text(999))
    def test_defect_evidence_and_readonly(self):
        self.c.execute('INSERT INTO mes_work_order_quantity_records VALUES(11,10,8,2,NULL)')
        self.c.execute("UPDATE mes_work_order_operations SET work_state='完了',completed_on='2026-12-14' WHERE id=11")
        before=self.c.total_changes
        text=self.text()
        self.assertIn('工程良品不足 2個',text)
        self.assertIn('良品 8個',text)
        self.assertIn('追加手配',text)
        self.assertEqual(before,self.c.total_changes)
    def test_route_and_part_isolation(self):
        self.c.execute("UPDATE mes_work_order_operations SET work_state='トラブル／停止中' WHERE id=11")
        for pid,part,route,seq,name in [(5,10,0,20,'対象後続'),(6,10,7,20,'別経路'),(7,20,0,20,'別部品'),(8,10,0,5,'前工程')]:
            self.c.execute('INSERT INTO procurements(id,part_id,route_id,process_order,processing_details) VALUES(?,?,?,?,?)',(pid,part,route,seq,name))
        text=self.text()
        self.assertIn('対象後続',text)
        for name in ('別経路','別部品','前工程'):
            self.assertNotIn(name,text)
        self.assertIn('再開見込み',text)
    def test_deleted_actual_disappears(self):
        self.c.execute('INSERT INTO mes_work_order_quantity_records VALUES(11,1,0,1,NULL)')
        self.assertIn('不良発生',self.text())
        self.c.execute("UPDATE mes_work_order_quantity_records SET deleted_at='deleted'")
        self.assertIsNone(self.text())
