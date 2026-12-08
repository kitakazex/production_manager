"""Guard ordinary individual procurement against an active bulk plan.
Planning fields are deliberately not treated as execution evidence.
"""

class ProcurementConflict(ValueError):
    pass


EVIDENCE = ('status', 'issue_date', 'actual_received_date',
            'requested_due_date', 'response_due_date')


def _normalized(field, value):
    return (str(value or '').strip() or '未手配') if field == 'status' else str(value or '').strip()


def active_bulk_number(conn, part_id):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bulk_procurement_demands'").fetchone():
        return None
    row = conn.execute("""SELECT o.order_no FROM bulk_procurement_demands d
        JOIN bulk_procurement_orders o ON o.id=d.bulk_order_id WHERE d.part_id=?""", (part_id,)).fetchone()
    return row[0] if row else None


def check_individual_progress(conn, data, previous=None):
    """Check a proposed ordinary write inside the caller's write transaction.

    Existing conflicts are not silently erased. Unchanged evidence and planning
    edits remain possible; new/changed progress on an active bulk demand is not
    an ordinary individual write. The replacement workflow is a separate task.
    """
    if previous is not None and 'part_id' in data and data['part_id'] != previous['part_id']:
        raise ProcurementConflict('既存の手配工程の対象部品は変更できません。対象部品を選択して新規工程を追加してください。')
    check_progress_preserved(data, previous)
    previous = dict(previous) if previous is not None else {}
    merged = dict(previous, **data)
    part_id = merged['part_id']
    current = {k: _normalized(k, merged.get(k)) for k in EVIDENCE}
    old = {k: _normalized(k, previous.get(k)) for k in EVIDENCE}
    active = any(v != ('未手配' if k == 'status' else '') for k, v in current.items())
    if not active:
        return
    changed = current != old or any(merged.get(k) != previous.get(k) for k in ('part_id','process_order','vendor','procurement_type','processing_details'))
    if not changed:
        return
    bulk = active_bulk_number(conn, part_id)
    if bulk:
        raise ProcurementConflict(f'まとめ手配 {bulk} に登録済みです。個別手配の進行情報を重複登録できません。計画の構成編集・取消を確認してください。実発注の差し替え処理は未実装です。')


def protection_reasons(row):
    """Conservative protection of recorded progress, not proof of a contract."""
    row = dict(row)
    labels = {'status':'手配状態', 'issue_date':'発行日', 'actual_received_date':'入荷日',
              'requested_due_date':'指示納期', 'response_due_date':'回答納期'}
    return [labels[k] for k in EVIDENCE if _normalized(k, row.get(k)) != ('未手配' if k == 'status' else '')]


def check_progress_preserved(data, previous):
    if previous is None or not protection_reasons(previous):
        return
    old = dict(previous)
    merged = dict(old, **data)
    # Preserve identity and vendor of an issued procurement. Dates may be
    # corrected, but not silently erased; ordinary forward progress is allowed.
    changed = [k for k in ('part_id','process_order','vendor','procurement_type','processing_details')
               if k in data and merged.get(k) != old.get(k)]
    for k in EVIDENCE:
        empty = '未手配' if k == 'status' else ''
        if _normalized(k, old.get(k)) != empty and _normalized(k, merged.get(k)) == empty:
            changed.append(k)
    states = ('未手配','発注済','納入済','入庫済','出庫済')
    a,b = (_normalized('status', r.get('status')) for r in (old,merged))
    if a in states and b in states and states.index(b) < states.index(a):
        changed.append('status')
    if changed:
        raise ProcurementConflict('進行済み手配の識別情報・進行記録を消去または巻き戻すことはできません。訂正・差し替えの専用処理は後続開発です。')


def check_part_progress_for_removal(conn, part_id):
    cur = conn.execute('SELECT * FROM procurements WHERE part_id=?', (part_id,))
    keys = [d[0] for d in cur.description]
    for row in cur:
        reasons = protection_reasons(dict(zip(keys,row)))
        if reasons:
            raise ProcurementConflict('進行情報あり（'+'、'.join(reasons)+'）：既存手配を維持します。')
