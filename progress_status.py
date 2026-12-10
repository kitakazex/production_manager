"""Fix23-D1-A: proposed progress vocabulary, independent of persisted status.

Order is for display only, not an allowed-transition graph or a progress rate.
No legacy conversion, state derivation, database access or automatic updates.
"""
from types import MappingProxyType
from procurement_types import owner_kind

OPERATION_STATUSES = MappingProxyType({
    '社内製作': ('未手配', '手配済', '着手中', '完了'),
    '社外製作': ('未手配', '発注済', '完了', '納品済'),
    '部品購入': ('未手配', '発注済', '納品済'),
})

# Initial proposal only; not yet used for persistence or state derivation.
PART_STATUS_CANDIDATES = (
    '未手配', '手配済', '納品済', '検査中', '入庫済', '出庫準備', '出庫済',
)


def operation_statuses(procurement_type: str) -> tuple[str, ...]:
    """Return choices for a confirmed canonical procurement type only."""
    owner_kind(procurement_type)
    return OPERATION_STATUSES[procurement_type]


def validate_operation_status(procurement_type: str, status: str) -> None:
    """Validate vocabulary membership, not whether a transition is allowed."""
    if status not in operation_statuses(procurement_type):
        raise ValueError(f'手配区分「{procurement_type}」では工程ステータス「{status}」は使用できません。')
