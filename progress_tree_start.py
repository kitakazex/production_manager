"""Explicit tree status transition -> linked execution start, atomically."""
from procurement_conflicts import ProcurementConflict
from procurement_types import PROCUREMENT_TYPES, owner_kind
from work_order_operations import update_order_operation_state, WorkOrderOperationError


def sync_start(conn, previous, current):
    if (previous['status'], current['status']) != ('未手配', '発注済'):
        return
    if current['procurement_type'] not in PROCUREMENT_TYPES:
        return
    if not conn.in_transaction:
        raise ProcurementConflict('手配更新トランザクションが必要です。')
    rows = conn.execute('''SELECT o.id,o.work_state,o.owner_kind,o.process_order,
        l.source_process_order,s.kind,s.part_id,s.route_id
        FROM mes_work_order_operation_sources l
        JOIN mes_work_order_operations o ON o.id=l.operation_id
        LEFT JOIN mes_work_order_sources s ON s.work_order_id=o.work_order_id
        WHERE l.procurement_id=? ORDER BY o.work_order_id,o.id''', (current['id'],)).fetchall()
    if not rows:
        return  # no issued operation to synchronize
    expected = 'individual_additional' if current['route_id'] else 'individual'
    for oid,state,owner,seq,source_seq,kind,part,route in rows:
        if (owner,seq,source_seq,kind,part,route) != (owner_kind(current['procurement_type']),current['process_order'],current['process_order'],expected,current['part_id'],current['route_id']):
            raise ProcurementConflict('製作指示工程との関連が一致しません。')
    if len({r[0] for r in rows}) != len(rows):
        raise ProcurementConflict('製作指示工程の関連が重複しています。')
    oid,state,*_ = rows[0]
    notice = (f'分割製作指示：先頭1件のみ自動連携対象です。残り{len(rows)-1}件は手動でフォローしてください。' if len(rows)>1 else None)
    if state != '未着手':
        return notice  # preserve started/stopped/completed work
    try:
        update_order_operation_state(conn, oid, '着手中', caller_transaction=True)
    except WorkOrderOperationError as exc:
        raise ProcurementConflict(f'製作指示への着手反映不可：{exc}') from exc
    return notice


def split_label(conn, operation_id):
    row = conn.execute('SELECT procurement_id FROM mes_work_order_operation_sources WHERE operation_id=?', (operation_id,)).fetchone()
    if not row or row[0] is None:
        return '—'
    ids = [r[0] for r in conn.execute('''SELECT o.id FROM mes_work_order_operation_sources l
        JOIN mes_work_order_operations o ON o.id=l.operation_id
        WHERE l.procurement_id=? ORDER BY o.work_order_id,o.id''', (row[0],))]
    if len(ids) <= 1:
        return '—'
    return '先頭・自動連携対象' if ids[0] == operation_id else '手動フォロー必要'
