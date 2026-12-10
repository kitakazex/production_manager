import sqlite3
import unittest
from test_additional_procurement_schema import database_class
from additional_procurement import register_additional_procurement


class PeopleTests(unittest.TestCase):
    def setUp(self):
        cls = database_class()
        self.db = cls.__new__(cls)
        self.c = self.db.conn = sqlite3.connect(':memory:')
        self.c.row_factory = sqlite3.Row
        self.addCleanup(self.c.close)
        self.db.create_schema()
        self.c.executescript("""INSERT INTO production_orders(id,series,production_no,created_at,updated_at) VALUES(1,'demo','2001','t','t');
        INSERT INTO parts(id,production_order_id,part_no,quantity,created_at,updated_at) VALUES(101,1,'A',10,'t','t');
        INSERT INTO procurements(id,part_id,process_order,created_at,updated_at) VALUES(12,101,10,'t','t');""")

    def register(self, proposer, approver):
        return register_additional_procurement(self.c, part_id=101, quantity=3, reason='部品紛失', proposer=proposer, approver=approver, source_step_ids=[12])

    def test_person_snapshot_survives_master_changes(self):
        person = self.db.save_choice_master('person', '起案者A')
        approver = self.db.save_choice_master('person', '承認者B')
        self.assertEqual(set(self.db.master_values('person')), {'起案者A', '承認者B'})
        self.register('起案者A', '承認者B')
        self.db.save_choice_master('person', '起案者C', item_id=person)
        self.db.delete_choice_master(approver)
        self.assertEqual(tuple(self.c.execute('SELECT proposer,approver FROM procurements WHERE is_additional=1').fetchone()), ('起案者A','承認者B'))

    def test_direct_names_do_not_create_master(self):
        self.register('未登録A', '未登録B')
        self.assertEqual(self.db.master_values('person'), [])

    def test_person_archive_and_restore(self):
        self.db.save_choice_master('person', '人物A')
        self.register('人物A', '外部承認者')
        archive, count = self.db.archive_scope('person')
        self.assertEqual(count, 1)
        self.assertEqual(self.db.master_values('person'), [])
        self.db.restore_archive(archive)
        self.assertEqual(self.db.master_values('person'), ['人物A'])
        self.db.clear_scope('person')
        self.assertEqual(tuple(self.c.execute('SELECT proposer,approver FROM procurements WHERE is_additional=1').fetchone()), ('人物A','外部承認者'))
