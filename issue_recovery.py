"""Describe source steps for repair without changing issuance policy or source data."""
from datetime import date
from procurement_types import inspect_type
from vendor_classification import resolve_vendor_name


def step_issues(kind, name, vendor, *, conn=None):
    info = inspect_type(kind)
    hints = []
    if info.state == "unset": hints.append("手配区分未設定")
    elif info.state == "legacy":
        hints.append("旧区分" + (f"・変更候補：{info.candidate}" if info.candidate else "・要確認"))
    if not (vendor or "").strip(): hints.append("担当未設定")
    elif conn is not None and resolve_vendor_name(conn, vendor) is None:
        hints.append("発注先・作業区マスタ未登録")
    if kind != "部品購入" and not (name or "").strip(): hints.append("加工内容未入力")
    return hints


def schedule_issues(step):
    """Individual route dates must be deliberately set, never inferred."""
    hints = []
    def valid(value):
        try:
            return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
        except ValueError:
            return False
    due, start = step.get('due_date'), step.get('planned_start_date')
    if not due:
        hints.append('計画納期未設定（部品日程の試算または工程編集）')
    elif not valid(due):
        hints.append('計画納期の形式不正')
    if start and not valid(start):
        hints.append('着手予定日の形式不正')
    if valid(start) and valid(due) and start > due:
        hints.append('着手予定日が計画納期より後')
    return hints


def repair_steps(key, source, *, conn=None):
    if not source:
        return []
    rows = []
    for step in source['steps']:
        if isinstance(step, dict):
            seq, kind, name, vendor = (step[k] for k in ('process_order','procurement_type','processing_details','vendor'))
            pid = step['id'] if key.kind.startswith('individual') else None
        else:
            seq, kind, name, vendor = step[:4]
            pid = None
        hints = step_issues(kind, name, vendor, conn=conn)
        if isinstance(step, dict): hints.extend(schedule_issues(step))
        rows.append((pid, f'{seq}工程：{kind or "未設定"} / {name or "---"} / {vendor or "未設定"}' + ('  ['+'、'.join(hints)+']' if hints else '')))
    return rows
