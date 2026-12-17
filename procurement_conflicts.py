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
    check_progress_preserved(data, previous, correction=definition_correction_allowed(conn, data, previous))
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


DEFINITION_FIELDS = ('procurement_type', 'processing_details', 'vendor')


def definition_correction_allowed(conn, data, previous):
    """Explicit, selected-step correction before execution is linked or received."""
    if previous is None or data.get('_confirm_definition_correction') is not True:
        return False
    old = dict(previous)
    if not protection_reasons(old) or not any(k in data and data[k] != old.get(k) for k in DEFINITION_FIELDS):
        return False
    if _normalized('status', old.get('status')) not in ('未手配', '発注済') or old.get('actual_received_date'):
        raise ProcurementConflict('納入・入庫等の実績がある工程はこの訂正操作の対象外です。')
    if any(_normalized(k, data.get(k, old.get(k))) != _normalized(k, old.get(k)) for k in EVIDENCE):
        raise ProcurementConflict('区分・担当の訂正と進行記録の変更は同時に行えません。')
    for table, sql, args in (
        ('mes_work_order_sources', 'SELECT 1 FROM mes_work_order_sources WHERE part_id=? AND route_id=?', (old['part_id'], old.get('route_id', 0))),
        ('mes_work_order_operation_sources', 'SELECT 1 FROM mes_work_order_operation_sources WHERE procurement_id=?', (old['id'],)),
    ):
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() and conn.execute(sql, args).fetchone():
            raise ProcurementConflict('製作指示に接続済みの手配はこの訂正操作の対象外です。')
    return True


def check_progress_preserved(data, previous, *, correction=False):
    if previous is None or not protection_reasons(previous):
        return
    old = dict(previous)
    merged = dict(old, **data)
    # Preserve identity and vendor of an issued procurement. Dates may be
    # corrected, but not silently erased; ordinary forward progress is allowed.
    changed = [k for k in ('part_id','process_order','vendor','procurement_type','processing_details')
               if k in data and merged.get(k) != old.get(k) and not (correction and k in DEFINITION_FIELDS)]
    for k in EVIDENCE:
        empty = '未手配' if k == 'status' else ''
        if _normalized(k, old.get(k)) != empty and _normalized(k, merged.get(k)) == empty:
            changed.append(k)
    states = ('未手配','発注済','納入済','検査済','入庫済','出庫準備','出庫済')
    a,b = (_normalized('status', r.get('status')) for r in (old,merged))
    a,b = ('入庫済' if x in ('入庫確認済','入庫','入庫済（確認）') else x for x in (a,b))
    if a in states and b in states and states.index(b) < states.index(a):
        changed.append('status')
    if changed:
        raise ProcurementConflict('進行済み手配の識別情報・進行記録を消去または巻き戻すことはできません。訂正・差し替えの専用処理は後続開発です。')


def normal_procurement_filter(conn):
    """SQL suffix for legacy operations that address the normal route only."""
    return ' AND is_additional=0' if any(r[1] == 'is_additional' for r in conn.execute('PRAGMA table_info(procurements)')) else ''


def check_part_progress_for_removal(conn, part_id, *, normal_only=False):
    cur = conn.execute('SELECT * FROM procurements WHERE part_id=?' + (normal_procurement_filter(conn) if normal_only else ''), (part_id,))
    keys = [d[0] for d in cur.description]
    for row in cur:
        record = dict(zip(keys,row))
        if record.get('is_additional'):
            raise ProcurementConflict('追加手配記録あり：部品要求を維持します。')
        reasons = protection_reasons(record)
        if reasons:
            raise ProcurementConflict('進行情報あり（'+'、'.join(reasons)+'）：既存手配を維持します。')


def check_additional_progress(data, previous, *, conn=None):
    """An explicitly registered additional route is independent of bulk coverage.

    Preserve recorded execution and route identity; only the selected step's
    ordinary editable fields may change. Registration metadata is not editable here.
    """
    old = dict(previous)
    if not old.get('is_additional'):
        raise ProcurementConflict('追加手配工程を指定してください。')
    for key in ('part_id', 'is_additional', 'route_id', 'additional_quantity',
                'reason', 'proposer', 'approver', 'remarks'):
        if key in data and data[key] != old.get(key):
            raise ProcurementConflict('追加手配の対象・登録情報は変更できません。')
    check_progress_preserved(data, old, correction=definition_correction_allowed(conn, data, old) if conn is not None else False)
