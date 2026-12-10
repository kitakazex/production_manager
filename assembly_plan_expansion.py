"""製番内の組立工程マスタ適用。既存生産計画は上書きしない。"""
from __future__ import annotations
import sqlite3
from datetime import datetime
from assembly_master_store import format_assembly_master_id

class AssemblyExpansionError(ValueError):
    pass


def ensure_assembly_plan_links(conn: sqlite3.Connection) -> None:
    conn.execute('''CREATE TABLE IF NOT EXISTS assembly_plan_master_links (
        production_order_id INTEGER PRIMARY KEY,
        master_id INTEGER NOT NULL,
        linked_at TEXT NOT NULL,
        FOREIGN KEY(production_order_id) REFERENCES production_orders(id) ON DELETE CASCADE,
        FOREIGN KEY(master_id) REFERENCES assembly_process_masters(id) ON DELETE RESTRICT
    )''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_assembly_plan_master_links_master ON assembly_plan_master_links(master_id)')
    conn.commit()


def preview_assembly_plan(conn: sqlite3.Connection, anchor_id: int):
    anchor = conn.execute('SELECT * FROM production_orders WHERE id=?',(anchor_id,)).fetchone()
    if anchor is None:
        raise AssemblyExpansionError('対象の生産計画が見つかりません。')
    same = conn.execute('SELECT * FROM production_orders WHERE production_no=? ORDER BY id', (anchor['production_no'],)).fetchall()
    if any(r['series'] != anchor['series'] for r in same):
        raise AssemblyExpansionError('同じ製番に異なる機種が混在しています。機種を確認してください。')
    masters = conn.execute('SELECT * FROM assembly_process_masters WHERE series=? ORDER BY process_order,id',(anchor['series'],)).fetchall()
    if not masters:
        raise AssemblyExpansionError(f"機種 {anchor['series']} に組立工程マスタがありません。")
    # 関連付けの判定範囲は対象製番のみ。他製番の工程は不足判定に使わない。
    links = {r['production_order_id']: r['master_id'] for r in conn.execute(
        '''SELECT l.production_order_id, l.master_id
           FROM assembly_plan_master_links AS l
           JOIN production_orders AS p ON p.id = l.production_order_id
           WHERE p.production_no = ?''', (anchor['production_no'],))}
    # 新形式のIDを持つ既存行は、明示的な紐づけがなくても判定できる。
    for r in same:
        if r['id'] not in links:
            matches = [m['id'] for m in masters if r['assembly_process']==format_assembly_master_id(m['id'])]
            if len(matches)==1:
                links[r['id']] = matches[0]
    assigned = [links[r['id']] for r in same if r['id'] in links]
    if len(assigned) != len(set(assigned)):
        raise AssemblyExpansionError('同じマスタ工程に複数の生産計画が対応しています。自動展開を中止しました。')
    return anchor, same, masters, links


def resolve_customer_due_date(rows):
    """製番内の既存顧客納期を参照する。空欄は既知の日付と競合しない。"""
    dates = {str(r['due_date']).strip() for r in rows if r['due_date'] and str(r['due_date']).strip()}
    if len(dates) > 1:
        raise AssemblyExpansionError('同じ製番に異なる顧客納期があります。既存の顧客納期を確認してください。')
    return next(iter(dates), None)


def expand_assembly_plan(conn: sqlite3.Connection, anchor_id: int, anchor_master_id: int) -> int:
    """選択行の対応工程を明示指定し、不足工程だけ作る。全体をトランザクションで処理。"""
    # 外部呼出時も必ず事前テーブルを作成してから実行。
    ensure_assembly_plan_links(conn)
    with conn:
        anchor, same, masters, links = preview_assembly_plan(conn, anchor_id)
        master_ids = {m['id'] for m in masters}
        if anchor_master_id not in master_ids:
            raise AssemblyExpansionError('指定された工程マスタは、この機種に属していません。')
        if anchor_id in links and links[anchor_id] != anchor_master_id:
            raise AssemblyExpansionError('選択行は別の工程マスタに紐づいています。')
        if anchor_master_id in [v for k,v in links.items() if k!=anchor_id and any(r['id']==k for r in same)]:
            raise AssemblyExpansionError('この工程は同じ製番の別の行に対応済みです。')
        unknown = [r['assembly_process'] for r in same if r['id']!=anchor_id and r['id'] not in links]
        if unknown:
            raise AssemblyExpansionError('未対応の既存組立工程があります: '+', '.join(unknown)+'。まず既存データとの対応を整理してください。')
        now = datetime.now().isoformat(timespec='seconds')
        conn.execute('INSERT OR IGNORE INTO assembly_plan_master_links (production_order_id,master_id,linked_at) VALUES (?,?,?)',(anchor_id,anchor_master_id,now))
        existing = set(links.values()) | {anchor_master_id}
        customer_due = resolve_customer_due_date(same) if master_ids - existing else None
        created = 0
        for m in masters:
            if m['id'] in existing:
                continue
            process = format_assembly_master_id(m['id'])
            conflict = conn.execute('SELECT 1 FROM production_orders WHERE production_no=? AND assembly_process=?',(anchor['production_no'],process)).fetchone()
            if conflict:
                raise AssemblyExpansionError(f'工程識別子 {process} が既存行と衝突しています。')
            cur=conn.execute('''INSERT INTO production_orders (
                series, production_no, delivery_user, due_date, assembly_process,
                parts_completion_date, parts_issue_start_date, parts_issue_end_date,
                assembly_start_date, witness_date, shipping_date,
                priority, state, notes, created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''', (
                anchor['series'],anchor['production_no'],anchor['delivery_user'],customer_due,process,
                None,None,None,None,None,None,anchor['priority'],'計画',
                f"組立工程マスタ {process} / {m['process_name']} から初期展開（予定日未設定）",now,now
            ))
            conn.execute('INSERT INTO assembly_plan_master_links(production_order_id, master_id, linked_at) VALUES (?,?,?)',(cur.lastrowid,m['id'],now))
            created += 1
        return created


RESET_FIELDS = ('parts_completion_date', 'parts_issue_start_date', 'parts_issue_end_date', 'assembly_start_date', 'assembly_finish_date')


def preview_bulk_assembly(conn, number, force=False, assignments=None):
    """One production number; never infer ambiguous legacy-row identity."""
    assignments = assignments or {}
    rows = [dict(r) for r in conn.execute('SELECT * FROM production_orders WHERE production_no=? ORDER BY id', (number,))]
    if not rows:
        raise AssemblyExpansionError('対象製番がありません。')
    if len({r['series'] for r in rows}) != 1:
        raise AssemblyExpansionError('同一製番に異なる機種が混在しています。')
    masters = [dict(r) for r in conn.execute('SELECT * FROM assembly_process_masters WHERE series=? ORDER BY process_order,id', (rows[0]['series'],))]
    if not masters:
        raise AssemblyExpansionError('組立工程マスタ未登録')
    ids = {m['id'] for m in masters}
    links = {r['production_order_id']: r['master_id'] for r in conn.execute('SELECT l.* FROM assembly_plan_master_links l JOIN production_orders p ON p.id=l.production_order_id WHERE p.production_no=?', (number,))}
    mapped = dict(links)
    placeholder = [r for r in rows if not r['assembly_process']]
    if placeholder:
        r = placeholder[0]
        if len(rows) != 1 or links or assignments or conn.execute('SELECT 1 FROM parts WHERE production_order_id=?',(r['id'],)).fetchone():
            raise AssemblyExpansionError('未展開行に既存工程・部品表が存在します。個別確認してください。')
        if any(r.get(k) for k in RESET_FIELDS + ('witness_date','shipping_date')):
            raise AssemblyExpansionError('未展開行に工程日程が存在します。日程を整理してから展開してください。')
        mapped[r['id']] = masters[0]['id']
    for r in rows:
        if r['id'] not in mapped:
            matches = [m['id'] for m in masters if r['assembly_process'] == format_assembly_master_id(m['id'])]
            if len(matches) == 1:
                mapped[r['id']] = matches[0]
    for rid, mid in assignments.items():
        if rid not in {r['id'] for r in rows} or rid in mapped or mid not in ids:
            raise AssemblyExpansionError('対応指定が無効です。')
        mapped[rid] = mid
    if not set(mapped.values()) <= ids or len(set(mapped.values())) != len(mapped):
        raise AssemblyExpansionError('既存工程の対応が競合しています。個別確認してください。')
    unknown = [r for r in rows if r['id'] not in mapped]
    missing = [m for m in masters if m['id'] not in mapped.values()]
    customer_due = resolve_customer_due_date(rows) if missing and not unknown else None
    return dict(number=number, rows=rows, masters=masters, links=links, mapped=mapped, unknown=unknown, missing=missing, customer_due=customer_due, force=force)


def apply_bulk_assembly(conn, plans, assignments_by_number=None):
    """Preserve production order IDs and children; reset internal dates only on force."""
    assignments_by_number = assignments_by_number or {}
    if conn.in_transaction:
        raise AssemblyExpansionError('別の更新処理が進行中です。')
    created = reset = linked = 0
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        for p in plans:
            if preview_bulk_assembly(conn, p['number'], p['force'], assignments_by_number.get(p['number'])) != p or p['unknown']:
                raise AssemblyExpansionError('確認後にデータが変更されたか、未対応工程があります。再確認してください。')
        now = datetime.now().isoformat(timespec='seconds')
        for p in plans:
            anchor = p['rows'][0]
            for rid, mid in p['mapped'].items():
                if rid not in p['links']:
                    if not next(r['assembly_process'] for r in p['rows'] if r['id']==rid):
                        conn.execute('UPDATE production_orders SET assembly_process=?,updated_at=? WHERE id=?',(format_assembly_master_id(mid),now,rid))
                    conn.execute('INSERT INTO assembly_plan_master_links VALUES (?,?,?)', (rid,mid,now)); linked += 1
                if p['force']:
                    conn.execute('UPDATE production_orders SET '+','.join(f'{k}=NULL' for k in RESET_FIELDS)+',updated_at=? WHERE id=?',(now,rid)); reset += 1
            for m in p['missing']:
                process = format_assembly_master_id(m['id'])
                cur = conn.execute('''INSERT INTO production_orders (series,production_no,delivery_user,due_date,assembly_process,priority,state,notes,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)''', (anchor['series'],p['number'],anchor['delivery_user'],p['customer_due'],process,anchor['priority'],'計画',f'組立工程マスタ {process} / {m["process_name"]} から初期展開（予定日未設定）',now,now))
                conn.execute('INSERT INTO assembly_plan_master_links VALUES (?,?,?)',(cur.lastrowid,m['id'],now)); created += 1
    return created, linked, reset
