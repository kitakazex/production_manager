"""UI policy for editing individual procurement steps (no data migration)."""
from procurement_types import PROCUREMENT_TYPES, inspect_type, validate_new_step, manufacturing_process_enabled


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
    # Preserve existing planning flexibility for unset and historical types.
    return manufacturing_process_enabled(selected) if selected in PROCUREMENT_TYPES else True


def edited_definition(selected, details, original_type=None, original_details=None):
    """Return stored values, preserving unchanged historical text verbatim."""
    if selected not in ('', *PROCUREMENT_TYPES) and selected != original_type:
        raise ValueError('手配区分を選択してください。')
    if selected == '部品購入':
        # An existing anomalous record is not silently rewritten by an unrelated edit.
        if original_type == selected:
            return selected, original_details or ''
        validate_new_step(selected, '')
        return selected, ''
    details = details if details == original_details else details.strip()
    if selected in PROCUREMENT_TYPES:
        validate_new_step(selected, details)
    return selected, details


def progress_tree_status_choices(values, current):
    """Logistics issue is reported in Work Orders, not this planning editor.
    An already-issued row can still be edited without rewriting its status.
    """
    restricted = ('出庫準備','出庫済')
    if current in restricted:
        return [current]
    result = list(dict.fromkeys(v for v in values if v not in restricted))
    if current not in result and current is not None:
        result.append(current)
    return result
