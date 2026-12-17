import sqlite3
import tempfile
import unittest
from pathlib import Path
from progress_facts import collect_facts, collect_database_facts


class FactsTests(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(':memory:')
        self.addCleanup(self.c.close)
        self.c.executescript('''
        CREATE TABLE parts(id,quantity);
        CREATE TABLE bulk_procurement_demands(part_id);
        CREATE TABLE procurements(id,part_id,route_id,process_order,procurement_type,status,actual_received_date,is_additional,additional_quantity);
        CREATE TABLE mes_work_orders(id,planned_quantity);
        CREATE TABLE mes_work_order_operations(id,work_order_id,work_state,completed_on,process_order,owner_kind);
        CREATE TABLE mes_work_order_operation_sources(operation_id,procurement_id,source_process_order);
        CREATE TABLE mes_work_order_sources(work_order_id,kind,part_id,route_id);
        CREATE TABLE mes_work_order_quantity_records(operation_id,processed_qty,good_qty,defective_qty,deleted_at);
        CREATE TABLE mes_work_order_handoffs(from_operation_id,to_operation_id,handed_qty,deleted_at);
        CREATE TABLE mes_work_order_deliveries(id,work_order_id,delivered_on,delivered_qty,created_at,deleted_at);
        CREATE TABLE bulk_procurement_orders(id);
        INSERT INTO parts VALUES(10,10);
        INSERT INTO procurements VALUES(1,10,0,10,'社内製作','未手配',NULL,0,NULL),(2,10,0,20,'社内製作','未手配',NULL,0,NULL),(3,10,1,10,'社内製作','未手配',NULL,1,2);
        INSERT INTO mes_work_orders VALUES(1,4),(2,6),(3,2),(4,3);
        INSERT INTO mes_work_order_operations VALUES(11,1,'着手中',NULL,10,'社内'),(12,1,'着手中',NULL,20,'社内'),(21,2,'未着手',NULL,10,'社内'),(22,2,'未着手',NULL,20,'社内'),(31,3,'未着手',NULL,10,'社内'),(41,4,'未着手',NULL,10,'社内');
        INSERT INTO mes_work_order_sources VALUES(1,'individual',10,0),(2,'individual',10,0),(3,'individual_additional',10,1);
        INSERT INTO mes_work_order_operation_sources VALUES(11,1,10),(12,2,20),(21,1,10),(22,2,20),(31,3,10);
        INSERT INTO mes_work_order_quantity_records VALUES(11,4,3,1,NULL),(11,99,99,0,'deleted'),(12,2,2,0,NULL);
        INSERT INTO mes_work_order_handoffs VALUES(11,12,2,NULL),(11,12,99,'deleted');
        INSERT INTO mes_work_order_deliveries VALUES(1,1,'2026-12-01',1,'now',NULL),(2,1,'2026-12-02',99,'now','deleted');
        ''')
        self.c.execute('BEGIN')

    def test_split(self):
        a,b,c=collect_facts(self.c).procurements
        self.assertEqual((a.instructed,b.instructed,c.instructed),(10,10,2))
        self.assertEqual((a.remaining_to_instruct,c.source_planned_quantity),(0,2))

    def test_quantities(self):
        a,b,_=collect_facts(self.c).procurements
        self.assertEqual((a.processed,a.good,a.defective,b.processed),(4,3,1,2))

    def test_handoff(self):
        a,b,_=collect_facts(self.c).procurements
        self.assertEqual((a.handed_out,b.handed_in),(2,2))

    def test_delivery_order_only(self):
        r=collect_facts(self.c)
        self.assertEqual((r.orders[0].delivered,len(r.orders[0].deliveries)),(1,1))
        self.assertEqual(sum(o.instructed for o in r.orders),15)

    def test_unlinked(self):
        r=collect_facts(self.c)
        self.assertEqual(r.unlinked_work_order_ids,(4,))
        self.assertEqual(r.unresolved_operation_ids,(41,))
        self.assertEqual(r.orders[-1].operations[0].operation_id,41)

    def test_mismatch(self):
        self.c.execute('UPDATE mes_work_order_operation_sources SET procurement_id=3 WHERE operation_id=11')
        r=collect_facts(self.c)
        self.assertIn(11,r.unresolved_operation_ids)
        self.assertEqual(r.procurements[0].instructed,6)

    def test_bulk_demand_not_supply(self):
        self.c.execute('INSERT INTO bulk_procurement_demands VALUES(10)')
        a,_,c=collect_facts(self.c).procurements
        self.assertIsNone(a.remaining_to_instruct)
        self.assertEqual(c.source_planned_quantity,2)

    def test_refresh_without_cache(self):
        self.assertEqual(collect_facts(self.c).procurements[0].good,3)
        self.c.execute('UPDATE mes_work_order_quantity_records SET good_qty=2,defective_qty=2 WHERE operation_id=11 AND deleted_at IS NULL')
        self.assertEqual(collect_facts(self.c).procurements[0].good,2)

    def test_no_write_and_transaction(self):
        before=self.c.total_changes
        collect_facts(self.c)
        self.assertEqual(before,self.c.total_changes)
        self.assertTrue(self.c.in_transaction)
        self.c.rollback()
        with self.assertRaises(ValueError): collect_facts(self.c)

    def test_missing_path(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'missing.db'
            with self.assertRaises(sqlite3.OperationalError): collect_database_facts(p)
            self.assertFalse(p.exists())
