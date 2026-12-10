"""Formal consolidated supply plans, distinct from demand and actual allocation."""
from datetime import date
from bulk_additional_procurement import ensure_bulk_additions, list_bulk_additions
import json
from bulk_procurement_candidates import evaluate, minimum_quantity, selection_snapshot, unavailable_requirements
from procurement_requirements import search_requirements, requirement_delivery_deadline


def ensure_bulk_orders(conn):
    with conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS bulk_procurement_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_no TEXT NOT NULL UNIQUE,
            part_no TEXT NOT NULL, quantity INTEGER NOT NULL CHECK(quantity>0),
            earliest_start TEXT NOT NULL, planned_start TEXT NOT NULL, planned_due TEXT NOT NULL,
            duration INTEGER NOT NULL CHECK(duration>0), minimum_quantity INTEGER NOT NULL CHECK(minimum_quantity>0),
            draft_name TEXT NOT NULL DEFAULT '', route_json TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
        conn.execute('''CREATE TABLE IF NOT EXISTS bulk_procurement_demands (
            bulk_order_id INTEGER NOT NULL REFERENCES bulk_procurement_orders(id) ON DELETE RESTRICT,
            part_id INTEGER NOT NULL UNIQUE REFERENCES parts(id) ON DELETE RESTRICT,
            production_no TEXT NOT NULL, assembly_process TEXT NOT NULL, quantity INTEGER NOT NULL CHECK(quantity>0),
            delivery_deadline TEXT NOT NULL, PRIMARY KEY(bulk_order_id,part_id))''')

        conn.execute("""CREATE TABLE IF NOT EXISTS bulk_procurement_cancellations (
            bulk_order_id INTEGER PRIMARY KEY REFERENCES bulk_procurement_orders(id) ON DELETE RESTRICT,
            reason TEXT NOT NULL CHECK(length(trim(reason))>0),
            snapshot_json TEXT NOT NULL,
            cancelled_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")

        conn.execute("""CREATE TABLE IF NOT EXISTS bulk_procurement_edits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bulk_order_id INTEGER NOT NULL REFERENCES bulk_procurement_orders(id) ON DELETE RESTRICT,
            reason TEXT NOT NULL CHECK(length(trim(reason))>0),
            before_json TEXT NOT NULL, after_json TEXT NOT NULL,
            edited_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")

        ensure_bulk_additions(conn)


def preview_cancellation(conn, oid):
    """Snapshot the formal plan, not any independent execution facts."""
    row = conn.execute('SELECT * FROM bulk_procurement_orders WHERE id=?', (oid,))
    fields = [d[0] for d in row.description]
    order = row.fetchone()
    if order is None:
        raise ValueError('まとめ手配が見つかりません。')
    if conn.execute('SELECT 1 FROM bulk_procurement_cancellations WHERE bulk_order_id=?', (oid,)).fetchone():
        raise ValueError('取消済みです。一覧を再確認してください。')
    order = dict(zip(fields, order))
    cur = conn.execute('SELECT * FROM bulk_procurement_demands WHERE bulk_order_id=? ORDER BY part_id', (oid,))
    fields = [d[0] for d in cur.description]
    demands = [dict(zip(fields, r)) for r in cur]
    if not demands:
        raise ValueError('有効な要求関連がありません。登録内容を確認してください。')
    # Independent progress is preserved, not evidence that this bulk plan was executed.
    independent = unavailable_requirements(conn, exclude_bulk_id=oid)
    return dict(order=order, demands=demands,
                remaining_restrictions={str(r['part_id']): independent[r['part_id']]
                    for r in demands if r['part_id'] in independent})


def cancel_bulk_order(conn, oid, reason, expected):
    """Cancel only the consolidated supply PLAN; never cancel an actual purchase."""
    reason = reason.strip()
    if not reason:
        raise ValueError('取消理由を入力してください。')
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mes_work_order_sources'").fetchone() and conn.execute('SELECT 1 FROM mes_work_order_sources WHERE bulk_order_id=?', (oid,)).fetchone():
            raise ValueError('製作指示発行済みのまとめ手配の構成変更・取消は未対応です。')
        actual = preview_cancellation(conn, oid)
        if actual != expected:
            raise ValueError('確認後に登録内容または制限が変わりました。再確認してください。')
        if list_bulk_additions(conn, oid):
            raise ValueError('追加手配が存在します。追加手配の取消機能が整うまでまとめ製番の取消はできません。')
        conn.execute('INSERT INTO bulk_procurement_cancellations(bulk_order_id,reason,snapshot_json) VALUES(?,?,?)',
                     (oid, reason, json.dumps(actual, ensure_ascii=False)))
        conn.execute('DELETE FROM bulk_procurement_demands WHERE bulk_order_id=?', (oid,))


def list_cancelled_orders(conn):
    return [tuple(r) for r in conn.execute("""SELECT o.id,o.order_no,o.part_no,o.quantity,
        o.planned_start,o.planned_due,o.duration,o.draft_name,o.created_at,c.cancelled_at,c.reason
        FROM bulk_procurement_orders o JOIN bulk_procurement_cancellations c ON c.bulk_order_id=o.id
        ORDER BY c.cancelled_at DESC,o.id DESC""")]


def cancellation_details(conn, oid):
    row = conn.execute('SELECT snapshot_json FROM bulk_procurement_cancellations WHERE bulk_order_id=?', (oid,)).fetchone()
    if row is None:
        raise ValueError('取消履歴が見つかりません。')
    return json.loads(row[0])


def preview_registration(conn, rows, earliest_start, duration, draft_name='', *, exclude_bulk_id=None):
    from working_calendar import WorkingCalendar
    if type(duration) is not int or not 1 <= duration <= 36500:
        raise ValueError('必要稼働日数を確認してください。')
    if not rows:
        raise ValueError('対象部品を選択してください。')
    current = {r[0]:r for r in search_requirements(conn)}
    fresh = [current.get(r[0]) for r in rows]
    if fresh != list(rows):
        raise ValueError('要求情報が変更されました。画面を開き直して確認してください。')
    part = rows[0][5]
    cal = WorkingCalendar.load(conn)
    minimum = minimum_quantity(conn,part)
    qty,due,available,start,state = evaluate(rows,minimum,earliest_start,duration,cal)
    if not state.startswith('まとめ手配候補'):
        raise ValueError(state)
    if len({(r[8],r[9]) for r in rows}) != 1:
        raise ValueError('同一品番の図番・材質に不一致があります。')
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    blocked = unavailable_requirements(conn, exclude_bulk_id=exclude_bulk_id)
    for r in rows:
        if r[0] in blocked:
            raise ValueError(f'{r[2]}：{blocked[r[0]]}')
    masters = conn.execute('SELECT id,route_name FROM route_masters WHERE part_no=?',(part,)).fetchall()
    if len(masters)!=1:
        raise ValueError('正式登録には単一の品番工程マスタが必要です。')
    route = [list(r) for r in conn.execute('''SELECT process_order,procurement_type,processing_details,vendor,lead_time_days,notes
        FROM route_master_steps WHERE route_master_id=? ORDER BY process_order''',(masters[0][0],))]
    if not route or any(type(r[4]) is not int or r[4]<1 for r in route):
        raise ValueError('品番工程マスタの工程・標準LTを確認してください。')
    mes = [list(r) for r in conn.execute('SELECT id,work_order_no FROM mes_work_orders WHERE part_no=? ORDER BY id',(part,))] if 'mes_work_orders' in tables else []
    return dict(part_no=part, quantity=qty, earliest_start=earliest_start.isoformat(), planned_start=start.isoformat(),
        planned_due=due.isoformat(), duration=duration, minimum_quantity=minimum, draft_name=draft_name.strip(),
        route=[masters[0][0],masters[0][1],route], mes=mes, selection=selection_snapshot(rows),
        demands=sorted([[r[0],r[2],r[4],r[7],requirement_delivery_deadline(r[10],cal).isoformat()] for r in rows]),
        available=available)


def register_bulk_order(conn, rows, earliest_start, duration, draft_name, expected):
    """Recheck under write lock; all-or-nothing. Do not modify source demands."""
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        actual=preview_registration(conn,rows,earliest_start,duration,draft_name)
        if actual!=expected:
            raise ValueError('確認後に登録条件が変更されました。再確認してください。')
        seq=conn.execute('SELECT COALESCE(MAX(id),0)+1 FROM bulk_procurement_orders').fetchone()[0]
        while True:
            number=f'BULK-{seq:06d}'
            if not conn.execute('SELECT 1 FROM production_orders WHERE production_no=? UNION ALL SELECT 1 FROM bulk_procurement_orders WHERE order_no=?',(number,number)).fetchone(): break
            seq+=1
        keys=('part_no','quantity','earliest_start','planned_start','planned_due','duration','minimum_quantity','draft_name')
        oid=conn.execute('''INSERT INTO bulk_procurement_orders(order_no,part_no,quantity,earliest_start,planned_start,planned_due,duration,minimum_quantity,draft_name,route_json)
            VALUES(?,?,?,?,?,?,?,?,?,?)''',(number,*(actual[k] for k in keys),json.dumps(actual['route'],ensure_ascii=False))).lastrowid
        conn.executemany('''INSERT INTO bulk_procurement_demands(bulk_order_id,part_id,production_no,assembly_process,quantity,delivery_deadline)
            VALUES(?,?,?,?,?,?)''',[(oid,*r) for r in actual['demands']])
        return number


def list_bulk_orders(conn):
    return [tuple(r) for r in conn.execute('''SELECT id,order_no,part_no,quantity,planned_start,planned_due,duration,draft_name,created_at FROM bulk_procurement_orders WHERE id NOT IN (SELECT bulk_order_id FROM bulk_procurement_cancellations) ORDER BY id DESC''')]


def order_details(conn, oid):
    row=conn.execute('SELECT route_json FROM bulk_procurement_orders WHERE id=?',(oid,)).fetchone()
    if not row: raise ValueError('まとめ手配が見つかりません。')
    demands=[tuple(r) for r in conn.execute('''SELECT d.production_no,d.assembly_process,d.quantity,d.delivery_deadline,
        p.quantity,p.part_no,o.production_no,o.assembly_process,o.parts_completion_date
        FROM bulk_procurement_demands d JOIN parts p ON p.id=d.part_id JOIN production_orders o ON o.id=p.production_order_id
        WHERE d.bulk_order_id=? ORDER BY d.delivery_deadline,d.production_no,d.part_id''',(oid,))]
    return demands,json.loads(row[0])


def supply_list_rows(conn, parts):
    """View of active supply only; original demand rows are never modified.

    Negative IDs are display-only keys for consolidated orders, not part IDs.
    """
    covered = {r[0] for r in conn.execute('SELECT part_id FROM bulk_procurement_demands')}
    from additional_procurement_view import additional_quantities
    extras = additional_quantities(conn)
    rows = []
    for part in parts:
        pid = part['id']
        if pid in covered and pid not in extras:
            continue
        row = dict(part)
        row['additional_quantity'] = extras.get(pid, 0)
        row['bulk_covered'] = pid in covered
        rows.append(row)
    for oid, number, part, qty, start, due, duration, name, created in list_bulk_orders(conn):
        label = conn.execute('''SELECT p.part_name FROM bulk_procurement_demands d JOIN parts p ON p.id=d.part_id
            WHERE d.bulk_order_id=? ORDER BY d.part_id LIMIT 1''',(oid,)).fetchone()
        rows.append(dict(id=-oid, production_no=number, assembly_process='まとめ手配', part_no=part,
                         part_name=label[0] if label else '', quantity=qty,
                         additional_quantity=sum(a['quantity'] for a in list_bulk_additions(conn,oid))))
    return sorted(rows,key=lambda r:(r['production_no'],r['assembly_process'],r['part_no'],r['id']))


def edit_snapshot(conn, oid):
    snapshot = preview_cancellation(conn, oid)
    snapshot['revision'] = conn.execute('SELECT COALESCE(MAX(id),0) FROM bulk_procurement_edits WHERE bulk_order_id=?',(oid,)).fetchone()[0]
    return snapshot


def preview_edit(conn, oid, rows, earliest_start, duration, original):
    before = edit_snapshot(conn, oid)
    if before != original:
        raise ValueError('編集中に元計画または保護条件が変わりました。画面を開き直してください。')
    order = before['order']
    if not rows or any(r[5] != order['part_no'] for r in rows):
        raise ValueError('同一品番の要求を選択してください。品番変更は取消・新規登録で行います。')
    plan = preview_registration(conn, rows, earliest_start, duration, order['draft_name'], exclude_bulk_id=oid)
    return dict(before=before, plan=plan)


def edit_bulk_order(conn, oid, rows, earliest_start, duration, reason, expected):
    reason = reason.strip()
    if not reason:
        raise ValueError('編集理由を入力してください。')
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mes_work_order_sources'").fetchone() and conn.execute('SELECT 1 FROM mes_work_order_sources WHERE bulk_order_id=?', (oid,)).fetchone():
            raise ValueError('製作指示発行済みのまとめ手配の構成変更・取消は未対応です。')
        actual = preview_edit(conn, oid, rows, earliest_start, duration, expected['before'])
        if actual != expected:
            raise ValueError('確認後に編集条件が変わりました。再確認してください。')
        plan = actual['plan']
        keys = ('quantity','earliest_start','planned_start','planned_due','duration','minimum_quantity')
        conn.execute('UPDATE bulk_procurement_orders SET '+','.join(k+'=?' for k in keys)+',route_json=? WHERE id=?',
                     (*(plan[k] for k in keys),json.dumps(plan['route'],ensure_ascii=False),oid))
        conn.execute('DELETE FROM bulk_procurement_demands WHERE bulk_order_id=?',(oid,))
        conn.executemany('INSERT INTO bulk_procurement_demands(bulk_order_id,part_id,production_no,assembly_process,quantity,delivery_deadline) VALUES(?,?,?,?,?,?)',[(oid,*r) for r in plan['demands']])
        after = preview_cancellation(conn, oid)
        conn.execute('INSERT INTO bulk_procurement_edits(bulk_order_id,reason,before_json,after_json) VALUES(?,?,?,?)',
                     (oid,reason,json.dumps(actual['before'],ensure_ascii=False),json.dumps(after,ensure_ascii=False)))
        return actual['before']['order']['order_no']


def list_edits(conn):
    return [tuple(r) for r in conn.execute('''SELECT e.id,o.order_no,e.edited_at,e.reason,e.before_json,e.after_json
        FROM bulk_procurement_edits e JOIN bulk_procurement_orders o ON o.id=e.bulk_order_id ORDER BY e.id DESC''')]


def released_requirement_history(conn, requirements):
    """Read-only plan release history keyed by BOM identity, not part number alone.

    requirements: iterable of (part_id, production_no, assembly_process, part_no).
    No inference about actual orders, contracts or allocation.
    """
    wanted = set(requirements)
    result = {}
    def collect(snapshot, retained, kind, when, reason):
        order = snapshot['order']
        for demand in snapshot['demands']:
            key = (demand['part_id'], demand['production_no'], demand['assembly_process'], order['part_no'])
            if key in wanted and demand['part_id'] not in retained:
                result.setdefault(key, []).append((when, order['order_no'], kind, demand['quantity'], reason))
    for when, reason, raw in conn.execute('SELECT cancelled_at,reason,snapshot_json FROM bulk_procurement_cancellations'):
        collect(json.loads(raw), set(), '計画取消', when, reason)
    for when, reason, before, after in conn.execute('SELECT edited_at,reason,before_json,after_json FROM bulk_procurement_edits'):
        collect(json.loads(before), {d['part_id'] for d in json.loads(after)['demands']}, '構成除外', when, reason)
    for records in result.values():
        records.sort(reverse=True)
    return result


def release_history_text(records):
    return '\n'.join(f'{when} / {number} / {kind} / {qty}個 / {reason}' for when,number,kind,qty,reason in records)
