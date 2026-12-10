"""Atomic registration of an additional procurement route (not yet wired to GUI).
No ordinary demand, issued data, or bulk membership is modified.
"""
from datetime import datetime

REASONS = ('必要数量の増加', '加工不良', '部品紛失', '部品破損',
           '他製番への貸出・融通', '発注先・供給元変更', '納期対応', 'その他')


def register_additional_procurement(conn, *, part_id, quantity, reason,
                                    proposer, approver, remarks='', source_step_ids):
    """Create an independent route from explicitly chosen normal steps.

    Each step carries the same route quantity, not an additive quantity.
    Copy only the route definition, never execution or dates. Caller must
    choose the source steps. No caller may use the live DB until integration.
    """
    if type(part_id) is not int or part_id <= 0:
        raise ValueError('対象部品が不正です。')
    if type(quantity) is not int or quantity <= 0:
        raise ValueError('追加数量は正の整数で指定してください。')
    if reason not in REASONS:
        raise ValueError('追加手配理由を選択してください。')
    if not isinstance(proposer, str) or not proposer.strip() or not isinstance(approver, str) or not approver.strip():
        raise ValueError('起案者・承認者を入力してください。')
    if not isinstance(remarks, str):
        raise ValueError('備考は文字列で指定してください。')
    ids = tuple(source_step_ids)
    if not ids or any(type(i) is not int or i <= 0 for i in ids) or len(set(ids)) != len(ids):
        raise ValueError('複製元の通常手配工程を重複なく指定してください。')
    if conn.in_transaction:
        raise RuntimeError('別の更新処理が進行中です。')
    conn.execute('BEGIN IMMEDIATE')
    try:
        if not conn.execute('SELECT 1 FROM parts WHERE id=?', (part_id,)).fetchone():
            raise ValueError('対象部品が存在しません。')
        steps = []
        for step_id in ids:
            row = conn.execute('''SELECT process_order,procurement_type,processing_details,vendor
                FROM procurements WHERE id=? AND part_id=? AND is_additional=0''', (step_id, part_id)).fetchone()
            if row is None:
                raise ValueError('複製元の通常手配工程が対象部品に存在しません。')
            steps.append(tuple(row))
        # Use a number above both prior row sequence and existing route IDs.
        # It is internal only, not an ERP order number.
        seq = conn.execute("SELECT seq FROM sqlite_sequence WHERE name='procurements'").fetchone()
        highest = conn.execute('SELECT COALESCE(MAX(route_id),0) FROM procurements').fetchone()[0]
        route_id = max(seq[0] if seq else 0, highest) + 1
        now = datetime.now().isoformat(timespec='seconds')
        for order, kind, detail, vendor in sorted(steps):
            conn.execute('''INSERT INTO procurements(part_id,process_order,procurement_type,
                processing_details,vendor,status,created_at,updated_at,is_additional,route_id,
                additional_quantity,reason,proposer,approver,remarks)
                VALUES(?,?,?,?,?,'未手配',?,?,1,?,?,?,?,?,?)''',
                (part_id, order, kind, detail, vendor, now, now, route_id, quantity,
                 reason, proposer.strip(), approver.strip(), remarks))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return route_id
