"""Formal consolidated supply plans, distinct from demand and actual allocation."""
from datetime import date
import json
from bulk_procurement_candidates import evaluate, minimum_quantity, selection_snapshot, unavailable_requirements
from procurement_requirements import search_requirements, requirement_delivery_deadline
from working_calendar import WorkingCalendar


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


def preview_registration(conn, rows, earliest_start, duration, draft_name=''):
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
    blocked = unavailable_requirements(conn)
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
    return [tuple(r) for r in conn.execute('''SELECT id,order_no,part_no,quantity,planned_start,planned_due,duration,draft_name,created_at FROM bulk_procurement_orders ORDER BY id DESC''')]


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
    rows = [dict(r) for r in parts if r['id'] not in covered]
    for oid, number, part, qty, start, due, duration, name, created in list_bulk_orders(conn):
        label = conn.execute('''SELECT p.part_name FROM bulk_procurement_demands d JOIN parts p ON p.id=d.part_id
            WHERE d.bulk_order_id=? ORDER BY d.part_id LIMIT 1''',(oid,)).fetchone()
        rows.append(dict(id=-oid, production_no=number, assembly_process='まとめ手配', part_no=part,
                         part_name=label[0] if label else '', quantity=qty))
    return sorted(rows,key=lambda r:(r['production_no'],r['assembly_process'],r['part_no'],r['id']))
