"""Candidate comparison only. No procurement, allocation or schedule writes."""
from datetime import date
import json
from procurement_requirements import requirement_delivery_deadline


def ensure_candidate_settings(conn):
    with conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS bulk_procurement_settings (
            part_no TEXT PRIMARY KEY, minimum_quantity INTEGER NOT NULL CHECK(minimum_quantity > 0))''')
        conn.execute('''CREATE TABLE IF NOT EXISTS bulk_procurement_drafts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, part_no TEXT NOT NULL,
            selection_json TEXT NOT NULL, earliest_start TEXT NOT NULL,
            duration INTEGER CHECK(duration > 0), result_json TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')


def minimum_quantity(conn, part_no):
    row = conn.execute('SELECT minimum_quantity FROM bulk_procurement_settings WHERE part_no=?', (part_no,)).fetchone()
    return row[0] if row else None


def save_minimum(conn, part_no, value):
    if not part_no or type(value) is not int or value < 1:
        raise ValueError('品番と1以上の最小手配個数を指定してください。')
    with conn:
        conn.execute('INSERT INTO bulk_procurement_settings VALUES (?,?) ON CONFLICT(part_no) DO UPDATE SET minimum_quantity=excluded.minimum_quantity', (part_no,value))


def unavailable_requirements(conn, *, exclude_bulk_id=None):
    """Reasons for requirements that cannot be used in a new supply plan."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    blocked = {}
    if 'bulk_procurement_demands' in tables and 'bulk_procurement_orders' in tables:
        for pid, number in conn.execute('SELECT d.part_id,o.order_no FROM bulk_procurement_demands d JOIN bulk_procurement_orders o ON o.id=d.bulk_order_id WHERE (? IS NULL OR o.id<>?)', (exclude_bulk_id,exclude_bulk_id)):
            blocked[pid] = f'まとめ手配登録済み：{number}'
    for (pid,) in conn.execute("""SELECT DISTINCT part_id FROM procurements WHERE is_additional=0 AND (
        status <> '未手配' OR COALESCE(issue_date,'')<>'' OR COALESCE(actual_received_date,'')<>''
        OR COALESCE(requested_due_date,'')<>'' OR COALESCE(response_due_date,'')<>'')"""):
        blocked.setdefault(pid, '個別手配の指示・回答・実績があります。')
    if 'manufacturing_steps' in tables:
        for (pid,) in conn.execute("SELECT DISTINCT part_id FROM manufacturing_steps WHERE progress_percent>0 OR completed_on IS NOT NULL OR COALESCE(work_state,'未着手')<>'未着手'"):
            blocked.setdefault(pid, '加工実績があります。')
    if 'part_flow_milestones' in tables:
        for (pid,) in conn.execute('SELECT DISTINCT part_id FROM part_flow_milestones'):
            blocked.setdefault(pid, '部品フロー実績があります。')
    if 'mes_work_order_sources' in tables:
        for (pid,) in conn.execute("SELECT DISTINCT part_id FROM mes_work_order_sources WHERE kind='individual'"):
            blocked.setdefault(pid, '個別製作指示が発行済みです。')
    return blocked


def selectable_requirement(row, blocked):
    """Ordinary demand eligibility shared by the candidate list and row checkbox."""
    return (row[0] not in blocked and not row[14] and row[11] not in ('完了','保留')
            and type(row[7]) is int and row[7] > 0)


def candidate_part_numbers(rows, blocked, search='', *, candidates_only=True):
    """Preselect compatible, eligible demands across serials; not formal approval.

    Quantity threshold, calendar and required days remain the explicit evaluation.
    A missing minimum or date must not hide a part before the user can set it.
    """
    from collections import defaultdict
    term = search.strip().casefold()
    matched = [r for r in rows if term in r[5].casefold()]
    if not candidates_only:
        return sorted({r[5] for r in matched})
    by_spec = defaultdict(set)
    for row in matched:
        if selectable_requirement(row, blocked):
            by_spec[(row[5], row[8], row[9])].add(row[2])
    return sorted({key[0] for key, serials in by_spec.items() if len(serials) >= 2})


def evaluate(rows, minimum, earliest_start, duration, calendar):
    """Rows are search_requirements tuples. Duration is user-confirmed for total quantity."""
    if not rows or len({r[0] for r in rows}) != len(rows) or len({r[5] for r in rows}) != 1:
        raise ValueError('同一品番の異なる部品明細を選択してください。')
    if any(type(r[7]) is not int or r[7] <= 0 for r in rows):
        raise ValueError('必要数量が不正です。')
    qty = sum(r[7] for r in rows)
    deadlines = [requirement_delivery_deadline(r[10], calendar) for r in rows]
    due = min(deadlines) if all(deadlines) else None
    available = max(0, calendar.count_working_days(earliest_start,due)) if due and earliest_start <= due else (0 if due else None)
    start = calendar.backward_schedule(due,duration)[0] if due and duration else None
    if len({r[2] for r in rows}) < 2:
        state = '個別手配：複数製番なし'
    elif any(r[14] or r[11] in ('完了','保留') for r in rows):
        state = '要確認：手配進行済み・完了・保留を含む'
    elif minimum is None or due is None:
        state = '判定保留：最小個数または集結日未設定'
    elif qty < minimum:
        state = '個別手配：最小個数未満'
    elif duration is None:
        state = '判定保留：まとめ数量の必要日数未確認'
    elif available < duration:
        state = '個別手配：日数不足（個別納期も要確認）'
    else:
        state = 'まとめ手配候補（能力・既手配は別途確認）'
    return qty,due,available,start,state


def list_drafts(conn):
    return [tuple(r) for r in conn.execute('SELECT id,name,part_no,updated_at FROM bulk_procurement_drafts ORDER BY id DESC')]


def selection_snapshot(rows):
    return sorted([[r[0],r[1],r[2],r[4],r[5],r[7],r[10]] for r in rows], key=lambda r:r[0])


def save_draft(conn, name, rows, earliest_start, duration, draft_id=None):
    from procurement_requirements import search_requirements
    from working_calendar import WorkingCalendar
    if not name.strip() or not rows:
        raise ValueError('検討案名と対象部品を指定してください。')
    if duration is not None and (type(duration) is not int or not 1 <= duration <= 36500):
        raise ValueError('必要日数が不正です。')
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        current = {r[0]:r for r in search_requirements(conn)}
        fresh = [current.get(r[0]) for r in rows]
        if any(r is None for r in fresh) or fresh != list(rows):
            raise ValueError('要求情報が変更されました。画面を再度開いて確認してください。')
        part=rows[0][5]
        minimum=minimum_quantity(conn,part)
        result=evaluate(rows,minimum,earliest_start,duration,WorkingCalendar.load(conn))
        values=(name.strip(),part,json.dumps(selection_snapshot(rows),ensure_ascii=False),earliest_start.isoformat(),duration,json.dumps({'quantity':result[0],'due':str(result[1]) if result[1] else None,'available':result[2],'start':str(result[3]) if result[3] else None,'state':result[4],'minimum':minimum},ensure_ascii=False))
        if draft_id is None:
            return conn.execute('INSERT INTO bulk_procurement_drafts(name,part_no,selection_json,earliest_start,duration,result_json) VALUES (?,?,?,?,?,?)',values).lastrowid
        if conn.execute('UPDATE bulk_procurement_drafts SET name=?,part_no=?,selection_json=?,earliest_start=?,duration=?,result_json=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',(*values,draft_id)).rowcount != 1:
            raise ValueError('検討案が見つかりません。')
        return draft_id


def load_draft(conn, draft_id):
    from procurement_requirements import search_requirements
    row=conn.execute('SELECT name,part_no,selection_json,earliest_start,duration,result_json FROM bulk_procurement_drafts WHERE id=?',(draft_id,)).fetchone()
    if row is None: raise ValueError('検討案が見つかりません。')
    name,part,raw,start,duration,history=row
    old=json.loads(raw); current={r[0]:r for r in search_requirements(conn)}
    rows=[current[s[0]] for s in old if s[0] in current and list(current[s[0]][:3])==s[:3] and current[s[0]][5]==part]
    now=selection_snapshot(rows)
    changed=now!=old
    quantity_changed=[s[:6] for s in now]!=[s[:6] for s in old]
    return name,part,rows,date.fromisoformat(start),None if quantity_changed else duration,changed,quantity_changed,json.loads(history)


def rename_draft(conn, draft_id, name):
    name = name.strip()
    if not name:
        raise ValueError('検討案名を指定してください。')
    with conn:
        if conn.execute('UPDATE bulk_procurement_drafts SET name=?,updated_at=CURRENT_TIMESTAMP WHERE id=?', (name,draft_id)).rowcount != 1:
            raise ValueError('検討案が見つかりません。')


def delete_draft(conn, draft_id):
    with conn:
        if conn.execute('DELETE FROM bulk_procurement_drafts WHERE id=?', (draft_id,)).rowcount != 1:
            raise ValueError('検討案が見つかりません。')
