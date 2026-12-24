"""UI policy for editing individual procurement steps (no data migration)."""
from procurement_types import PROCUREMENT_TYPES, inspect_type, validate_new_step


def edit_choices(original=None, master_values=None):
    """Only canonical new choices; the current historical value is a keep option."""
    ordered = [v for v in (master_values or ()) if v in PROCUREMENT_TYPES]
    ordered += [v for v in PROCUREMENT_TYPES if v not in ordered]
    choices = [('未設定', '')] + [(v, v) for v in ordered]
    if original is not None and original not in PROCUREMENT_TYPES and original != '':
        info = inspect_type(original)
        label = f'旧区分：{original}（現状維持）'
        if info.candidate:
            label += f' → 変更候補：{info.candidate}'
        choices.append((label, original))
    return choices


def process_editable(selected):
    # Processing content is editable independently of procurement classification.
    return True


def edited_definition(selected, details, original_type=None, original_details=None):
    """Return stored values, preserving unchanged historical text verbatim."""
    if selected not in ('', *PROCUREMENT_TYPES) and selected != original_type:
        raise ValueError('手配区分を選択してください。')
    details = details if details == original_details else details.strip()
    if selected in PROCUREMENT_TYPES:
        validate_new_step(selected, details)
    return selected, details


def progress_tree_status_choices(values, current, *, linked_intermediate=False):
    """Logistics issue is reported in Work Orders, not this planning editor.
    An already-issued row can still be edited without rewriting its status.
    """
    if linked_intermediate:
        # Historical intermediate receipts remain visible, not newly assignable.
        return list(dict.fromkeys(('未手配','発注済',current))) if current in ('未手配','発注済') else [current]
    restricted = ('出庫準備','出庫済')
    if current in restricted:
        return [current]
    result = list(dict.fromkeys(v for v in values if v not in restricted))
    if current not in result and current is not None:
        result.append(current)
    return result
