import sqlite3
import tempfile
import unittest
from pathlib import Path
from progress_diagnostics import diagnose_database


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'test.db'
        self.conn = sqlite3.connect(self.path)
        self.addCleanup(self.conn.close)
        self.conn.executescript('''
        CREATE TABLE procurements(id,part_id,route_id,process_order,procurement_type,status,actual_received_date);
        CREATE TABLE mes_work_orders(id,planned_quantity);
        CREATE TABLE mes_work_order_operations(id,work_order_id,work_state,completed_on,process_order,owner_kind);
        CREATE TABLE mes_work_order_operation_sources(operation_id,procurement_id,source_process_order);
        CREATE TABLE mes_work_order_sources(work_order_id,kind,part_id,route_id);
        CREATE TABLE mes_work_order_quantity_records(operation_id,deleted_at);
        CREATE TABLE bulk_procurement_orders(id);
        INSERT INTO procurements VALUES(1,10,0,10,'社内製作','未手配',NULL),(2,10,1,10,'社内製作','発注済',NULL);
        INSERT INTO mes_work_orders VALUES(1,3),(2,4),(3,5);
        INSERT INTO mes_work_order_operations VALUES(11,1,'着手中',NULL,10,'社内'),(12,2,'未着手',NULL,10,'社内'),(13,3,'未着手',NULL,10,'社内');
        INSERT INTO mes_work_order_sources VALUES(1,'individual',10,0),(2,'individual',10,0);
        INSERT INTO mes_work_order_operation_sources VALUES(11,1,10),(12,1,10);
        INSERT INTO mes_work_order_quantity_records VALUES(11,NULL),(11,'deleted');
        ''')

    def report(self):
        self.conn.commit()
        return diagnose_database(self.path)

    def test_split_and_deleted_records(self):
        a,b = self.report().procurements
        self.assertEqual([o.operation_id for o in a.operations],[11,12])
        self.assertEqual(a.operations[0].quantity_record_count,1)
        self.assertIn('legacy_unarranged_with_work_evidence',a.reasons)
        self.assertEqual(b.operations,())

    def test_missing_link(self):
        r = self.report()
        self.assertEqual(r.unlinked_work_order_ids,(3,))
        self.assertEqual(r.unresolved_operation_ids,(13,))

    def test_route_mismatch(self):
        self.conn.execute('UPDATE mes_work_order_operation_sources SET procurement_id=2 WHERE operation_id=11')
        self.assertIn(11,self.report().unresolved_operation_ids)

    def test_owner_mismatch(self):
        self.conn.execute("UPDATE mes_work_order_operations SET owner_kind='社外' WHERE id=11")
        self.assertIn(11,self.report().unresolved_operation_ids)

    def test_dates_not_completion(self):
        self.conn.execute("UPDATE procurements SET actual_received_date='2026-12-01' WHERE id=1")
        a = self.report().procurements[0]
        self.assertIn('legacy_unarranged_with_received_date',a.reasons)
        self.assertEqual(a.compatibility.candidate,'未手配')

    def test_readonly(self):
        self.conn.commit()
        before = self.path.read_bytes()
        diagnose_database(self.path)
        self.assertEqual(before,self.path.read_bytes())

    def test_bulk_scope(self):
        self.conn.execute("INSERT INTO mes_work_order_sources VALUES(3,'bulk',NULL,0)")
        self.conn.execute('INSERT INTO mes_work_order_operation_sources VALUES(13,NULL,10)')
        self.conn.execute('INSERT INTO bulk_procurement_orders VALUES(8)')
        r=self.report()
        self.assertEqual(r.bulk_work_order_ids,(3,))
        self.assertEqual(r.bulk_order_ids,(8,))
        self.assertEqual(r.unresolved_operation_ids,())

    def test_missing_database(self):
        p=self.path.with_name('missing.db')
        with self.assertRaises(sqlite3.OperationalError):
            diagnose_database(p)
        self.assertFalse(p.exists())
