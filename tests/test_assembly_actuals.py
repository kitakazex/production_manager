import ast
from types import SimpleNamespace
from datetime import date, datetime
from pathlib import Path
import re
import sqlite3
import unittest
from typing import Any

import pandas as pd
from assembly_actuals import ASSEMBLY_STATES, update_assembly_state


class AssemblyActualsTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(':memory:')
        self.conn.row_factory = sqlite3.Row
        self.addCleanup(self.conn.close)
        self.main = (Path(__file__).resolve().parents[1] / 'main.py').read_text(encoding='utf-8-sig')
        for name in ('production_orders', 'import_history'):
            sql = re.search(r'CREATE TABLE IF NOT EXISTS ' + name + r' \(.*?\);', self.main, re.S).group()
            self.conn.execute(sql)
        self.conn.executemany('''INSERT INTO production_orders(series,production_no,assembly_process,state,
            assembly_start_date,assembly_finish_date,created_at,updated_at) VALUES('M','JOB',?,?, '2027-01-12','2027-01-13','t','t')''',
            [('ID-1','計画'), ('ID-2','保留'), ('','計画')])
        self.conn.commit()

    def state(self, order_id):
        return self.conn.execute('SELECT state FROM production_orders WHERE id=?',(order_id,)).fetchone()[0]

    def test_shared_state_and_isolation(self):
        before = dict(self.conn.execute('SELECT * FROM production_orders WHERE id=1').fetchone())
        for old, new in [('計画','進行中'),('進行中','完了'),('完了','保留'),('保留','計画')]:
            self.assertTrue(update_assembly_state(self.conn, 1, old, new, mode=SimpleNamespace(enabled=True)))
            self.assertEqual(self.state(1), new)
            self.assertEqual(self.state(2), '保留')
        after = dict(self.conn.execute('SELECT * FROM production_orders WHERE id=1').fetchone())
        for field in before.keys()-{'state','updated_at'}:
            self.assertEqual(before[field],after[field])

    def test_stale_unknown_and_unexpanded(self):
        for args in [(1,'進行中','完了'),(1,'計画','不明'),(3,'計画','進行中'),(999,'計画','完了')]:
            with self.assertRaises(ValueError):
                update_assembly_state(self.conn,*args)
        self.assertEqual(self.state(1),'計画')
        self.assertEqual(self.state(3),'計画')
        self.assertFalse(update_assembly_state(self.conn,1,'計画','計画'))

    def test_plan_import_preserves_state_when_unspecified(self):
        # Run the actual planning import method without importing the Qt application.
        tree = ast.parse(self.main)
        cls = next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='Database')
        method = next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='upsert_order_rows')
        parse = next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='parse_date')
        env = dict(datetime=datetime,date=date,Any=Any,pd=pd,ORDER_STATES=list(ASSEMBLY_STATES))
        exec(compile(ast.Module(body=[parse,method],type_ignores=[]),'main.py','exec'),env)
        class Context:
            pass
        db = Context(); db.conn = self.conn
        update_assembly_state(self.conn,1,'計画','完了')
        base = dict(series='M',production_no='JOB',assembly_process='ID-1')
        for row in [base, {**base, 'state':''}, {**base,'state':'不明'}]:
            self.assertEqual(env['upsert_order_rows'](db,[row],'fixture')[1],1)
            self.assertEqual(self.state(1),'完了')
        # Explicit valid status import remains compatible with the former format.
        env['upsert_order_rows'](db,[{**base,'state':'保留'}],'fixture')
        self.assertEqual(self.state(1),'保留')


if __name__ == '__main__':
    unittest.main()
