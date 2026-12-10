"""Additional supply plans owned by a BULK order, never by its demands."""
import json
from additional_procurement import REASONS


def ensure_bulk_additions(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS bulk_procurement_additions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        bulk_order_id INTEGER NOT NULL REFERENCES bulk_procurement_orders(id) ON DELETE RESTRICT,
        quantity INTEGER NOT NULL CHECK(typeof(quantity)='integer' AND quantity>0),
        reason TEXT NOT NULL CHECK(length(trim(reason))>0),
        proposer TEXT NOT NULL CHECK(length(trim(proposer))>0),
        approver TEXT NOT NULL CHECK(length(trim(approver))>0),
        remarks TEXT NOT NULL DEFAULT '', route_json TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')


def bulk_source(conn, oid):
    row = conn.execute('''SELECT id,order_no,part_no,quantity,route_json FROM bulk_procurement_orders o
        WHERE id=? AND NOT EXISTS (SELECT 1 FROM bulk_procurement_cancellations c WHERE c.bulk_order_id=o.id)''', (oid,)).fetchone()
    if row is None:
        raise ValueError('有効なまとめ製番が見つかりません。')
    return tuple(row)


def register_bulk_addition(conn, *, bulk_order_id, quantity, reason, proposer, approver, remarks='', source_step_ids, expected):
    if type(quantity) is not int or quantity <= 0:
        raise ValueError('追加数量は正の整数で指定してください。')
    if reason not in REASONS or not all(isinstance(s,str) and s.strip() for s in (proposer,approver)):
        raise ValueError('理由・起案者・承認者を入力してください。')
    if not isinstance(remarks,str):
        raise ValueError('備考は文字列で指定してください。')
    ids = tuple(source_step_ids)
    if not ids or any(type(i) is not int for i in ids) or len(set(ids)) != len(ids):
        raise ValueError('複製元工程を選択してください。')
    if conn.in_transaction:
        raise RuntimeError('別の更新処理が進行中です。')
    conn.execute('BEGIN IMMEDIATE')
    try:
        source = bulk_source(conn,bulk_order_id)
        if source != expected:
            raise ValueError('まとめ手配の内容が変更されました。開き直してください。')
        steps = json.loads(source[4])[2]
        by_order = {s[0]:s for s in steps}
        if len(by_order)!=len(steps) or not set(ids)<=by_order.keys():
            raise ValueError('複製元工程が変更されました。')
        selected = [by_order[i] for i in sorted(ids)]
        aid = conn.execute('''INSERT INTO bulk_procurement_additions
            (bulk_order_id,quantity,reason,proposer,approver,remarks,route_json) VALUES(?,?,?,?,?,?,?)''',
            (bulk_order_id,quantity,reason,proposer.strip(),approver.strip(),remarks,json.dumps(selected,ensure_ascii=False))).lastrowid
        conn.commit()
        return aid
    except BaseException:
        conn.rollback()
        raise


def list_bulk_additions(conn, oid):
    cur=conn.execute('SELECT * FROM bulk_procurement_additions WHERE bulk_order_id=? ORDER BY id',(oid,))
    fields=[d[0] for d in cur.description]
    result=[]
    for row in cur:
        record=dict(zip(fields,row)); record['steps']=json.loads(record['route_json']); result.append(record)
    return result


def bulk_addition_detail(row):
    return f"追加手配：{row['quantity']}個\n理由：{row['reason']}\n起案者：{row['proposer']}\n承認者：{row['approver']}\n備考：{row['remarks']}\n登録日時：{row['created_at']}"
