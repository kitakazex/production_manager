"""Test the period action without requiring a graphical Qt environment."""
import ast
from datetime import date
from pathlib import Path
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from working_calendar_store import ensure_calendar_tables, set_period


class CalendarPeriodActionTests(unittest.TestCase):
    def setUp(self):
        tree = ast.parse((Path(__file__).resolve().parents[1] / 'working_calendar_ui.py').read_text(encoding='utf-8-sig'))
        action = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == 'apply_period')
        self.messages = SimpleNamespace(StandardButton=SimpleNamespace(Yes=1), question=Mock(return_value=1), warning=Mock())
        ns = dict(date=date, QMessageBox=self.messages, set_period=set_period)
        exec(compile(ast.Module(body=[action], type_ignores=[]), 'working_calendar_ui.py', 'exec'), ns)
        self.apply = ns['apply_period']
        self.conn = sqlite3.connect(':memory:')
        self.addCleanup(self.conn.close)
        ensure_calendar_tables(self.conn)
        def field(value):
            return SimpleNamespace(date=lambda:SimpleNamespace(toString=lambda _fmt:value))
        self.mode = SimpleNamespace(currentData=Mock(return_value=True),currentText=Mock(return_value='稼働日'))
        self.widget = SimpleNamespace(conn=self.conn,start=field('2027-01-02'),end=field('2027-01-03'),
                                      mode=self.mode,note=SimpleNamespace(text=lambda:'検証'),refresh=Mock())

    def overrides(self):
        return self.conn.execute('SELECT day,working,note FROM working_calendar_overrides ORDER BY day').fetchall()

    def test_period_working_and_nonworking(self):
        self.apply(self.widget)
        self.assertEqual(self.overrides(),[('2027-01-02',1,'検証'),('2027-01-03',1,'検証')])
        self.mode.currentData.return_value=False
        self.mode.currentText.return_value='非稼働日'
        self.apply(self.widget)
        self.assertEqual(self.overrides(),[('2027-01-02',0,'検証'),('2027-01-03',0,'検証')])

    def test_cancel_and_invalid_mode_preserve_existing(self):
        self.apply(self.widget)
        before=self.overrides()
        self.messages.question.return_value=0
        self.mode.currentData.return_value=False
        self.apply(self.widget)
        self.assertEqual(self.overrides(),before)
        self.messages.question.reset_mock()
        self.mode.currentData.return_value=None
        self.apply(self.widget)
        self.messages.warning.assert_called_once()
        self.messages.question.assert_not_called()
        self.assertEqual(self.overrides(),before)
