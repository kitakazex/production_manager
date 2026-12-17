import unittest
from datetime import date
import test_progress_completion as fixture
from work_order_deliveries import create_work_order_delivery_tables
from progress_attention import operation_attention, attention_judgement, is_late

class AttentionTests(unittest.TestCase):
    def setUp(self):
        fixture.CompletionProjectionTests.setUp(self)
        self.c.execute('ALTER TABLE procurements ADD COLUMN due_date TEXT')
        self.c.execute('ALTER TABLE mes_work_orders ADD COLUMN required_date TEXT')
        self.c.commit()
        create_work_order_delivery_tables(self.c)
        self.today = date(2026,12,14)
    def flags(self,pid=1):
        return operation_attention(self.c,pid,self.today)
    def complete(self):
        self.c.execute("UPDATE mes_work_order_operations SET work_state='完了',completed_on='2026-12-14' WHERE id=11")
    def test_partial_not_shortage(self):
        self.c.execute('INSERT INTO mes_work_order_quantity_records VALUES(11,2,2,0,NULL)')
        self.assertEqual(self.flags(),())
    def test_all_bad_completed_and_independent(self):
        self.c.execute('INSERT INTO mes_work_order_quantity_records VALUES(11,10,0,10,NULL)')
        self.complete()
        self.assertEqual(self.flags(),('工程良品不足 10個','不良発生 10個'))
        self.assertEqual(self.flags(2),())
    def test_deleted_not_actual(self):
        self.c.execute("INSERT INTO mes_work_order_quantity_records VALUES(11,10,0,10,'deleted')")
        self.complete()
        self.assertEqual(self.flags(),('完了実績未登録',))
    def test_stop_and_overdue(self):
        self.c.execute("UPDATE procurements SET due_date='2026-12-13' WHERE id=1")
        self.c.execute("UPDATE mes_work_order_operations SET work_state='トラブル／停止中' WHERE id=11")
        self.assertEqual(self.flags(),('工程納期超過','工程停止'))
        self.complete()
        self.assertNotIn('工程納期超過',self.flags())
    def test_delivery_due_and_remaining(self):
        self.c.execute("UPDATE mes_work_orders SET required_date='2026-12-13' WHERE id=1")
        self.assertIn('納品期限超過 10個未納',self.flags())
        self.c.execute("UPDATE mes_work_orders SET required_date='2026-12-14' WHERE id=1")
        self.assertEqual(self.flags(),())
    def test_unlinked_and_readonly(self):
        before=self.c.total_changes
        self.assertIsNone(self.flags(999))
        self.assertEqual(self.flags(),())
        self.assertEqual(before,self.c.total_changes)
    def test_combination(self):
        base=('納期超過','red',True)
        self.assertEqual(attention_judgement((),base,True),('完了','green',False))
        label,color,problem=attention_judgement(('工程良品不足 2個','納品期限超過 2個未納'),base,True)
        self.assertTrue(problem and is_late(label)); self.assertEqual(color,'red')
        self.assertEqual(attention_judgement(None,base,True),base)

    def test_delivery_cumulative_and_deleted(self):
        self.c.execute("UPDATE mes_work_orders SET required_date='2026-12-13' WHERE id=1")
        self.c.execute("INSERT INTO mes_work_order_deliveries(work_order_id,delivered_on,delivered_qty,created_at) VALUES(1,'2026-12-12',4,'now')")
        self.assertIn('納品期限超過 6個未納',self.flags())
        self.c.execute("INSERT INTO mes_work_order_deliveries(work_order_id,delivered_on,delivered_qty,created_at) VALUES(1,'2026-12-12',6,'now')")
        self.assertEqual(self.flags(),())
        self.c.execute("UPDATE mes_work_order_deliveries SET deleted_at='deleted' WHERE delivered_qty=6")
        self.assertIn('納品期限超過 6個未納',self.flags())
    def test_split_and_intermediate(self):
        self.c.execute("UPDATE mes_work_orders SET required_date='2026-12-13' WHERE id=1")
        self.c.execute("INSERT INTO mes_work_order_operations VALUES(12,1,20,'次工程','社内','A','未着手',NULL)")
        self.assertEqual(self.flags(),())
        self.c.execute("INSERT INTO mes_work_order_sources VALUES(5,'individual',10,0)")
        self.assertIsNone(self.flags())
