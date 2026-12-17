"""Fix23-D1-C1: inspect legacy procurement status without migration.

Candidates are hypotheses, not current states or verified business events.
No normalization, database access, persistence or transition execution.
"""
from dataclasses import dataclass
from types import MappingProxyType

from procurement_types import TypeInspection, inspect_type
from progress_status import validate_operation_status

LEGACY_STATUSES = ('未手配', '発注済', '納入済', '入庫済', '出庫済')

# A missing mapping means that the legacy label alone supplies no candidate.
_CANDIDATES = MappingProxyType({
    '社内製作': MappingProxyType({'未手配': '未手配', '発注済': '手配済'}),
    '社外製作': MappingProxyType({'未手配': '未手配', '発注済': '発注済', '納入済': '納品済'}),
    '部品購入': MappingProxyType({'未手配': '未手配', '発注済': '発注済', '納入済': '納品済'}),
})


@dataclass(frozen=True)
class CompatibilityInspection:
    procurement_type: TypeInspection
    original_status: str | None
    status_kind: str
    candidate: str | None
    reasons: tuple[str, ...]


def inspect_legacy_status(procurement_type: str | None,
                          status: str | None) -> CompatibilityInspection:
    """Classify an explicitly legacy-source value; never confirm a new state.

    Both type and status problems are reported independently. Even a matching
    label requires business evidence before it can become a current state.
    """
    info = inspect_type(procurement_type)
    if status is not None and not isinstance(status, str):
        raise ValueError('旧ステータスは文字列で指定してください。')
    kind = ('unset' if status is None or not status.strip() else
            'legacy' if status in LEGACY_STATUSES else 'unknown')
    reasons = []
    if info.state != 'canonical':
        reasons.append('procurement_type_unconfirmed')
    if kind != 'legacy':
        reasons.append('status_unset' if kind == 'unset' else 'status_unknown')
    candidate = None
    if not reasons:
        candidate = _CANDIDATES[procurement_type].get(status)
        if candidate is not None:
            validate_operation_status(procurement_type, candidate)
            reasons.append('business_evidence_required')
        else:
            reasons.append('legacy_meaning_requires_review')
    return CompatibilityInspection(info, status, kind, candidate, tuple(reasons))
