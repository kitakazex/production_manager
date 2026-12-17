import unittest
import test_progress_completion as fixture
from progress_delivery_projection import delivery_labels
from work_order_deliveries import (create_work_order_delivery_tables, register_delivery,
                                   update_delivery, delete_delivery, WorkOrderDeliveryError)
from unittest.mock import patch

class DeliveryProjectionTests(unittest.TestCase):
    def setUp(self):
        fixture.CompletionProjectionTests.setUp(self)
        create_work_order_delivery_tables(self.c)
        self.c.execute('INSERT INTO mes_work_order_quantity_records VALUES(11,10,10,0,NULL)')
        self.c.commit()
    def test_empty_and_unlinked(self):
        self.assertEqual(delivery_labels(self.c,1), {'納品累計':'0 個','未納数量':'10 個','納品状態':'未納'})
        self.assertEqual(set(delivery_labels(self.c,999).values()), {'未連携'})
    def test_partial_full_edit_delete(self):
        # Minimal projection fixture omits unrelated route schema; real delivery validator covered separately.
        with patch('work_order_deliveries.list_quantity_inconsistencies', return_value=[]):
            a=register_delivery(self.c,1,'2026-12-14',4)
            self.assertEqual(delivery_labels(self.c,1)['納品状態'],'分納・残あり')
            b=register_delivery(self.c,1,'2026-12-14',6)
            self.assertEqual(delivery_labels(self.c,1)['納品状態'],'完納')
            update_delivery(self.c,b,'2026-12-14',5)
            self.assertEqual(delivery_labels(self.c,1)['未納数量'],'1 個')
            delete_delivery(self.c,a)
            self.assertEqual(delivery_labels(self.c,1)['納品累計'],'5 個')
        self.assertEqual(delivery_labels(self.c,2)['納品累計'],'0 個')
    def test_intermediate_not_delivery(self):
        self.c.execute("INSERT INTO mes_work_order_operations VALUES(12,1,20,'次工程','社内','A','未着手',NULL)")
        self.assertEqual(set(delivery_labels(self.c,1).values()), {'対象外（最終工程）'})
    def test_split_protected(self):
        self.c.execute("INSERT INTO mes_work_order_sources VALUES(5,'individual',10,0)")
        self.assertEqual(set(delivery_labels(self.c,1).values()), {'未連携'})
    def test_no_write(self):
        before=self.c.total_changes
        delivery_labels(self.c,1)
        self.assertEqual(self.c.total_changes,before)
