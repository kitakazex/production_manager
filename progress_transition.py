"""Fix23-D1-B: candidate transition rules for confirmed operation-level events.

Pure policy only. Callers must verify event evidence and aggregation scope first.
Not a database update API; no inferred events, rollback or quantity aggregation.
"""
from types import MappingProxyType
from progress_status import validate_operation_status

# Event identifiers describe business facts, not UI button clicks.
OPERATION_TRANSITIONS = MappingProxyType({
    '社内製作': MappingProxyType({
        ('未手配', 'internal_arranged'): '手配済',
        ('手配済', 'work_started'): '着手中',
        ('着手中', 'manufacturing_completed'): '完了',
    }),
    '社外製作': MappingProxyType({
        ('未手配', 'external_ordered'): '発注済',
        ('発注済', 'manufacturing_completed'): '完了',
        ('完了', 'operation_received'): '納品済',
    }),
    '部品購入': MappingProxyType({
        ('未手配', 'external_ordered'): '発注済',
        ('発注済', 'operation_received'): '納品済',
    }),
})


def next_operation_status(procurement_type: str, current: str, event: str) -> str:
    """Return the candidate next state for an already verified business event.

    Strict forward edges only. Unsupported, repeated or out-of-order events
    raise ValueError; this function is not an event replay or persistence API.
    """
    validate_operation_status(procurement_type, current)
    if not isinstance(event, str):
        raise ValueError('業務事象は文字列で指定してください。')
    target = OPERATION_TRANSITIONS[procurement_type].get((current, event))
    if target is None:
        raise ValueError(f'手配区分「{procurement_type}」の「{current}」から業務事象「{event}」による遷移は未定義です。')
    return target


def available_operation_events(procurement_type: str, current: str) -> tuple[str, ...]:
    """Return defined candidate events; does not assert evidence exists."""
    validate_operation_status(procurement_type, current)
    return tuple(event for state, event in OPERATION_TRANSITIONS[procurement_type] if state == current)
