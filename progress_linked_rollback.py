"""C4: conservative, status-only correction of an unambiguous linked start."""
from datetime import datetime
from procurement_types import PROCUREMENT_TYPES, owner_kind
from procurement_conflicts import active_bulk_number
from work_order_operations import WorkOrderOperationError


def linked_operation(conn, pid):
    """Require one individual source and one matching operation; never guess splits."""
    cur = conn.execute('SELECT * FROM procurements WHERE id=?', (pid,))
    row = cur.fetchone()
    if row is None:
        raise WorkOrderOperationError('手配工程がありません。')
    p = dict(zip((d[0] for d in cur.description), row))
    rows = conn.execute('''SELECT o.id,o.work_order_id,o.work_state,o.owner_kind,o.process_order,
        l.source_process_order,s.kind,s.part_id,s.route_id
        FROM mes_work_order_operation_sources l
        JOIN mes_work_order_operations o ON o.id=l.operation_id
        LEFT JOIN mes_work_order_sources s ON s.work_order_id=o.work_order_id
        WHERE l.procurement_id=?''', (pid,)).fetchall()
    if len(rows) != 1:
        raise WorkOrderOperationError('分割指示または関連不足のため、連携訂正できません。')
    oid, wid, state, owner, seq, source_seq, kind, part, route = rows[0]
    ptype = p['procurement_type']
    if (ptype not in PROCUREMENT_TYPES or bool(p['is_additional']) != bool(p['route_id']) or
        (owner,seq,source_seq,kind,part,route) != (owner_kind(ptype),p['process_order'],p['process_order'],
        'individual_additional' if p['route_id'] else 'individual',p['part_id'],p['route_id'])):
        raise WorkOrderOperationError('手配工程との関連が一致しません。')
    if conn.execute('SELECT COUNT(*) FROM mes_work_order_operation_sources WHERE operation_id=?',(oid,)).fetchone()[0] != 1 or conn.execute('SELECT COUNT(*) FROM mes_work_order_sources WHERE part_id=? AND route_id=?',(part,route)).fetchone()[0] != 1:
        raise WorkOrderOperationError('分割指示または関連重複のため、連携訂正できません。')
    if not route and active_bulk_number(conn,part):
        raise WorkOrderOperationError('まとめ手配の供給元は連携訂正できません。')
    return p, oid, wid, state


def rollback_linked_start(conn, pid, step_id, *, mode):
    if not getattr(mode,'enabled',False) or not conn.in_transaction:
        raise WorkOrderOperationError('管理者モードと更新トランザクションが必要です。')
    p, oid, wid, state = linked_operation(conn,pid)
    if oid != step_id or p['status'] not in ('未手配','発注済') or p.get('actual_received_date'):
        raise WorkOrderOperationError('納入以降の状態・入荷実績または関連不一致のため連携訂正できません。')
    if state not in ('未着手','着手中','トラブル／停止中','完了'):
        raise WorkOrderOperationError('工程状態が不正なため連携訂正できません。')
    # Incoming supply remains a valid fact even when the receiving operation
    # has not started. Protect its own actuals, outgoing supply and deliveries.
    for sql,args in (
        ('SELECT 1 FROM mes_work_order_quantity_records WHERE operation_id=? AND deleted_at IS NULL',(oid,)),
        ('SELECT 1 FROM mes_work_order_handoffs WHERE from_operation_id=? AND deleted_at IS NULL',(oid,)),
        ('SELECT 1 FROM mes_work_order_deliveries WHERE work_order_id=? AND deleted_at IS NULL',(wid,)),
        ("SELECT 1 FROM mes_work_order_operations WHERE work_order_id=? AND process_order>? AND work_state!='未着手'",(wid,p['process_order'])),
    ):
        if conn.execute(sql,args).fetchone():
            raise WorkOrderOperationError('数量・引渡・納品実績または後続工程の着手があるため巻き戻せません。')
    if p['status'] != '未手配':
        conn.execute('UPDATE procurements SET status=?,updated_at=? WHERE id=?',('未手配',datetime.now().isoformat(timespec='seconds'),pid))
