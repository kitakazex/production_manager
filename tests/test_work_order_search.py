import unittest
import sqlite3
from work_order_search import filter_work_orders, source_part_names, display_part_names


class WorkOrderSearchTests(unittest.TestCase):
    def setUp(self):
        self.rows = [(1, 'WO-001', 'P-100'), (2, 'WO-002', 'P-200'), (3, 'WO-003', 'P-100')]
        self.labels = {1: 'JOB-A', 2: 'BULK-1（要求元：JOB-A、JOB-B）', 3: '手配元未接続'}
        self.names = {1: ['ブラケット'], 2: ['軸']}

    def search(self, query):
        return [r[0] for r in filter_work_orders(self.rows, self.labels, self.names, query)]

    def test_empty(self):
        self.assertEqual(self.search('  '), [1, 2, 3])

    def test_number_and_part(self):
        self.assertEqual(self.search('ｗｏ－００１'), [1])
        self.assertEqual(self.search('p-100'), [1, 3])

    def test_source_and_bulk(self):
        self.assertEqual(self.search('job-a'), [1, 2])
        self.assertEqual(self.search('JOB-B'), [2])

    def test_and_and_name(self):
        self.assertEqual(self.search('job-a ブラケット'), [1])
        self.assertEqual(self.search('JOB-B P-100'), [])

    def test_names_use_source_identity(self):
        with sqlite3.connect(':memory:') as c:
            c.executescript('''CREATE TABLE mes_work_order_sources(work_order_id,kind,part_id,bulk_order_id);
            CREATE TABLE parts(id,part_name);
            CREATE TABLE bulk_procurement_demands(bulk_order_id,part_id);
            INSERT INTO parts VALUES(1,'A'),(2,'B'),(3,'C');
            INSERT INTO mes_work_order_sources VALUES(1,'individual',1,NULL),(2,'bulk',NULL,8),(3,'individual_additional',2,NULL),(4,'bulk_additional',NULL,8);
            INSERT INTO bulk_procurement_demands VALUES(8,2),(8,3);''')
            before = c.total_changes
            self.assertEqual(source_part_names(c), {1:['A'],2:['B','C'],3:['B'],4:['B','C']})
            self.assertEqual(c.total_changes, before)


class WorkOrderNameDisplayTests(unittest.TestCase):
    def test_missing_and_blank_names(self):
        self.assertEqual(display_part_names([]), '—')
        self.assertEqual(display_part_names([None, '', '  ']), '—')

    def test_bulk_names_are_deduplicated_and_stable(self):
        self.assertEqual(display_part_names(['軸', 'ブラケット', '軸', ' 軸 ']), 'ブラケット、軸')

    def test_master_reference_only_when_source_name_missing(self):
        from item_master import ensure_item_master, save_item
        with sqlite3.connect(':memory:') as c:
            c.executescript("""CREATE TABLE mes_work_orders(id,part_no);
            CREATE TABLE mes_work_order_sources(work_order_id,kind,part_id,bulk_order_id);
            CREATE TABLE parts(id,part_name);
            CREATE TABLE bulk_procurement_demands(bulk_order_id,part_id);
            INSERT INTO mes_work_orders VALUES(1,'P'),(2,'P');
            INSERT INTO parts VALUES(1,'既存実績名');
            INSERT INTO mes_work_order_sources VALUES(1,'individual',1,NULL);""")
            ensure_item_master(c)
            save_item(c,'P','標準品名')
            self.assertEqual(source_part_names(c),{1:['既存実績名'],2:['標準品名']})
