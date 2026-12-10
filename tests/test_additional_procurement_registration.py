import sqlite3
import unittest
from test_db_fixture import make_test_db
from additional_procurement import register_additional_procurement


class RegistrationTests(unittest.TestCase):
    def setUp(self):
        self.c = make_test_db(row_factory=sqlite3.Row)
        self.addCleanup(self.c.close)
        self.c.execute("UPDATE procurements SET status='発注済',vendor='A社',requested_due_date='2026-12-20',notes='旧記録' WHERE id=1")
        self.c.commit()

    def add(self, **overrides):
        args = dict(part_id=1, quantity=3, reason='部品紛失', proposer='鏃', approver='栞', source_step_ids=[1])
        args.update(overrides)
        return register_additional_procurement(self.c, **args)

    def test_normal_and_additional(self):
        old = tuple(self.c.execute('SELECT * FROM procurements WHERE id=1').fetchone())
        route = self.add(remarks='貸出\n役職：責任者')
        row = self.c.execute('SELECT * FROM procurements WHERE route_id=?', (route,)).fetchone()
        self.assertEqual((row['part_id'],row['process_order'],row['additional_quantity'],row['is_additional']), (1,10,3,1))
        self.assertEqual((row['status'],row['requested_due_date'],row['notes'],row['remarks']), ('未手配',None,'','貸出\n役職：責任者'))
        self.assertEqual(old, tuple(self.c.execute('SELECT * FROM procurements WHERE id=1').fetchone()))
        self.assertEqual(self.c.execute('SELECT quantity FROM parts WHERE id=1').fetchone()[0],2)
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.execute("INSERT INTO procurements(part_id,process_order,created_at,updated_at) VALUES(1,10,'t','t')")

    def test_multiple_routes(self):
        a,b = self.add(), self.add(quantity=2)
        self.assertNotEqual(a,b)
        self.assertEqual(self.c.execute('SELECT additional_quantity FROM procurements WHERE part_id=1 AND is_additional=1 ORDER BY route_id').fetchall()[1][0],2)

    def test_required_fields(self):
        for args in ({'reason':''},{'reason':'不明な選択肢'},{'proposer':'　'},{'approver':None},{'quantity':0},{'quantity':True},{'quantity':1.5}):
            with self.subTest(args=args), self.assertRaises(ValueError): self.add(**args)
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM procurements WHERE is_additional=1').fetchone()[0],0)

    def test_optional_remarks(self):
        route=self.add(reason='その他',proposer='未登録者',approver='外部責任者')
        self.assertEqual(tuple(self.c.execute('SELECT proposer,approver,remarks FROM procurements WHERE route_id=?',(route,)).fetchone()),('未登録者','外部責任者',''))

    def test_target_fixed(self):
        for args in ({'part_id':999},{'source_step_ids':[2]},{'source_step_ids':[1,2]},{'source_step_ids':[1,1]},{'source_step_ids':[]}):
            with self.subTest(args=args), self.assertRaises(ValueError): self.add(**args)
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM procurements WHERE is_additional=1').fetchone()[0],0)

    def test_route_multiple_steps(self):
        i=self.c.execute("INSERT INTO procurements(part_id,process_order,created_at,updated_at) VALUES(1,20,'t','t')").lastrowid
        self.c.commit()
        route=self.add(source_step_ids=[1,i])
        rows=self.c.execute('SELECT process_order,additional_quantity FROM procurements WHERE route_id=? ORDER BY process_order',(route,)).fetchall()
        self.assertEqual([tuple(r) for r in rows],[(10,3),(20,3)])

    def test_rollback(self):
        i=self.c.execute("INSERT INTO procurements(part_id,process_order,created_at,updated_at) VALUES(1,20,'t','t')").lastrowid
        self.c.execute("CREATE TRIGGER fail_second BEFORE INSERT ON procurements WHEN NEW.is_additional=1 AND NEW.process_order=20 BEGIN SELECT RAISE(ABORT,'test'); END")
        self.c.commit()
        with self.assertRaises(sqlite3.IntegrityError): self.add(source_step_ids=[1,i])
        self.assertEqual(self.c.execute('SELECT COUNT(*) FROM procurements WHERE is_additional=1').fetchone()[0],0)
        self.assertFalse(self.c.in_transaction)

    def test_pending_transaction_preserved(self):
        self.c.execute("UPDATE parts SET notes='pending' WHERE id=1")
        with self.assertRaises(RuntimeError): self.add()
        self.assertTrue(self.c.in_transaction)
        self.c.rollback()

    def test_no_additional_as_source(self):
        route=self.add()
        i=self.c.execute('SELECT id FROM procurements WHERE route_id=?',(route,)).fetchone()[0]
        with self.assertRaises(ValueError): self.add(source_step_ids=[i])

    def test_bulk_membership_preserved(self):
        self.c.executescript('CREATE TABLE bulk_procurement_demands(part_id INTEGER, bulk_order_id INTEGER); INSERT INTO bulk_procurement_demands VALUES(1,99);')
        self.add()
        self.assertEqual(tuple(self.c.execute('SELECT * FROM bulk_procurement_demands').fetchone()),(1,99))
