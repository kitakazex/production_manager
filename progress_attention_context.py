"""Read-only investigation hints; no inferred shortage or automatic countermeasure."""
from progress_attention import operation_attention
from progress_quantity_projection import procurement_quantities


def investigation_text(conn, procurement_id, today):
    flags = operation_attention(conn, procurement_id, today)
    if not flags:
        return None
    q = procurement_quantities(conn, procurement_id)
    row = conn.execute('SELECT part_id, route_id, process_order FROM procurements WHERE id=?', (procurement_id,)).fetchone()
    if q is None or row is None:
        return None
    part, route, seq = row
    later = conn.execute('''SELECT process_order, processing_details, due_date FROM procurements
        WHERE part_id=? AND route_id IS ? AND process_order>? ORDER BY process_order,id''', (part, route, seq)).fetchall()
    lines = ['検出根拠：' + ' / '.join(flags),
             f'指示 {q.instructed}個 / 加工 {q.processed}個 / 良品 {q.good}個 / 不良 {q.defective}個 / 引渡 {q.handed_out}個']
    if later:
        lines.append('影響確認先（同じ手配経路の後続工程）：')
        lines.extend(f'工程 {n} {name or "（名称未設定）"} / 計画納期 {due or "未設定"}' for n,name,due in later)
    else:
        lines.append('影響確認先：部品必要日・組立日程（後続手配工程なし）')
    hints = []
    if any(f.startswith(('工程良品不足','不良発生')) for f in flags):
        hints.append('不良原因と良品・引渡数量を確認し、追加手配や在庫補填の要否を検討')
    if '完了実績未登録' in flags:
        hints.append('製作指示の数量実績を確認・訂正')
    if '工程停止' in flags:
        hints.append('停止原因と再開見込みを確認')
    if any(f.startswith(('工程納期超過','納品期限超過')) for f in flags):
        hints.append('担当先・納品見込み・後続日程を確認')
    lines.append('次の確認候補：' + ' / '.join(hints))
    lines.append('後続工程への影響や純不足は未確定。対策は利用者が判断します。')
    return '\n'.join(lines)
