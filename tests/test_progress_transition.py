import unittest
from progress_status import OPERATION_STATUSES
from progress_transition import (OPERATION_TRANSITIONS, next_operation_status,
                                 available_operation_events)


class ProgressTransitionTests(unittest.TestCase):
    def test_internal_path(self):
        self.assert_path('社内製作', ('internal_arranged', 'work_started', 'manufacturing_completed'))

    def test_external_path(self):
        self.assert_path('社外製作', ('external_ordered', 'manufacturing_completed', 'operation_received'))

    def test_purchase_path(self):
        self.assert_path('部品購入', ('external_ordered', 'operation_received'))

    def assert_path(self, kind, events):
        states = OPERATION_STATUSES[kind]
        for current, event, expected in zip(states, events, states[1:]):
            self.assertEqual(available_operation_events(kind, current), (event,))
            self.assertEqual(next_operation_status(kind, current, event), expected)
        self.assertEqual(available_operation_events(kind, states[-1]), ())

    def test_all_other_edges_rejected(self):
        events = ('internal_arranged', 'external_ordered', 'work_started',
                  'manufacturing_completed', 'operation_received', 'work_order_issued',
                  'rollback', 'part_received', 'stocked', '', None, [])
        for kind, states in OPERATION_STATUSES.items():
            for state in states:
                for event in events:
                    if event not in available_operation_events(kind, state):
                        with self.subTest(kind=kind, state=state, event=event):
                            with self.assertRaises(ValueError):
                                next_operation_status(kind, state, event)

    def test_invalid_vocabulary(self):
        for kind, state in [('外注加工', '未手配'), ('部品購入', '完了'), ('社内製作', '入庫済')]:
            with self.assertRaises(ValueError):
                next_operation_status(kind, state, 'external_ordered')
            with self.assertRaises(ValueError):
                available_operation_events(kind, state)

    def test_rules_immutable(self):
        with self.assertRaises(TypeError):
            OPERATION_TRANSITIONS['社内製作'] = {}
        with self.assertRaises(TypeError):
            OPERATION_TRANSITIONS['社内製作'][('未手配', 'rollback')] = '完了'
