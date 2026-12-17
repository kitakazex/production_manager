"""C3: explicit execution start -> legacy procurement state, in same transaction."""
from datetime import datetime
from procurement_types import PROCUREMENT_TYPES, owner_kind


def display_status(kind, status):
    if status in ('入庫確認済','入庫','入庫済（確認）'): return '入庫済'
    return '手配済' if kind == '社内製作' and status == '発注済' else status


def sync_execution_start(conn, step_id):
    from work_order_operations import WorkOrderOperationError
    if not conn.in_transaction:
        raise WorkOrderOperationError('更新トランザクションが必要です')
    links = conn.execute('''SELECT l.procurement_id,l.source_process_order,o.process_order,
        o.owner_kind,s.kind,s.part_id,s.route_id
        FROM mes_work_order_operation_sources l
        JOIN mes_work_order_operations o ON o.id=l.operation_id
        LEFT JOIN mes_work_order_sources s ON s.work_order_id=o.work_order_id
        WHERE l.operation_id=?''',(step_id,)).fetchall()
    if not links:
        return
    if len(links)!=1:
        raise WorkOrderOperationError('製作指示工程の関連が重複しています。')
    pid, source_seq, seq, owner, kind, part, route = links[0]
    if pid is None:
        return  # bulk linkage is not an individual procurement ID
    row=conn.execute('SELECT status,procurement_type,part_id,route_id,process_order,is_additional FROM procurements WHERE id=?',(pid,)).fetchone()
    if row is None:
        raise WorkOrderOperationError('手配工程がありません。')
    status,ptype,ppart,proute,pseq,additional=row
    if (bool(additional)!=bool(proute) or ptype not in PROCUREMENT_TYPES or owner_kind(ptype)!=owner or
        (part,route,seq,source_seq,kind)!=(ppart,proute,pseq,pseq,'individual_additional' if proute else 'individual')):
        raise WorkOrderOperationError('手配工程との関連が一致しません。')
    if status == '未手配':
        from procurement_conflicts import check_individual_progress, check_additional_progress, ProcurementConflict
        cur=conn.execute('SELECT * FROM procurements WHERE id=?',(pid,))
        old=dict(zip((d[0] for d in cur.description),cur.fetchone()))
        try:
            if additional:
                check_additional_progress({'status':'発注済'},old,conn=conn)
            else:
                check_individual_progress(conn,{'status':'発注済'},old)
        except ProcurementConflict as exc:
            raise WorkOrderOperationError(str(exc)) from exc
        conn.execute('UPDATE procurements SET status=?,updated_at=? WHERE id=?',('発注済',datetime.now().isoformat(timespec='seconds'),pid))
    elif status not in ('発注済','納入済','検査済','入庫済','入庫確認済','出庫準備','出庫済'):
        raise WorkOrderOperationError('手配ステータスが未定義です。')
