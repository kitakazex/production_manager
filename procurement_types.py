"""Canonical procurement types. No implicit migration of historical values."""
from dataclasses import dataclass

PROCUREMENT_TYPES = ('社内製作', '社外製作', '部品購入')
_OWNER = dict(zip(PROCUREMENT_TYPES, ('社内', '社外', '社外')))
# Suggestions only: callers must not persist these without explicit confirmation.
_LEGACY_CANDIDATES = {
    '社内加工': '社内製作', '外注加工': '社外製作',
    '購入品': '部品購入', '材料': '部品購入',
}


@dataclass(frozen=True)
class TypeInspection:
    original: str | None
    state: str
    candidate: str | None = None


def inspect_type(value: str | None) -> TypeInspection:
    """Distinguish canonical, unselected and historical values without rewriting."""
    if value is not None and not isinstance(value, str):
        raise ValueError('手配区分は文字列で指定してください。')
    if value is None or not value.strip():
        return TypeInspection(value, 'unset')
    if value in PROCUREMENT_TYPES:
        return TypeInspection(value, 'canonical')
    return TypeInspection(value, 'legacy', _LEGACY_CANDIDATES.get(value))


def owner_kind(value: str) -> str:
    """Execution classification derives exclusively from confirmed procurement type."""
    if value not in PROCUREMENT_TYPES:
        raise ValueError('手配区分を社内製作・社外製作・部品購入から確定してください。')
    return _OWNER[value]


def manufacturing_process_enabled(value: str | None) -> bool:
    """A manufacturing operation is only applicable to confirmed manufacturing."""
    return value in ('社内製作', '社外製作')


def validate_new_step(value: str | None, process: str | None, *, allow_unset: bool = False) -> None:
    """Validate a new/explicitly edited definition; never erase historical content."""
    info = inspect_type(value)
    if process is not None and not isinstance(process, str):
        raise ValueError('製作工程は文字列で指定してください。')
    if info.state == 'unset' and allow_unset:
        return
    owner_kind(value)
    if value == '部品購入' and process and process.strip():
        raise ValueError('部品購入には製作工程を指定しません。')
