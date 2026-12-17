"""Explicit status-only correction for individual procurement steps."""
from datetime import datetime
from procurement_conflicts import ProcurementConflict, active_bulk_number

STATES = ('未手配','発注済','納入済','入庫済','出庫済')


def rollback_status(conn, pid, expected, target, *, mode, confirmed=False):
    if not mode.enabled or confirmed is not True:
        raise ProcurementConflict('管理者モードと明示確認が必要です。')
    if conn.in_transaction:
        raise ProcurementConflict('別の更新処理が進行中です。')
    conn.execute('BEGIN IMMEDIATE')
    try:
        cur=conn.execute('SELECT * FROM procurements WHERE id=?',(pid,))
        row=cur.fetchone()
        old=dict(zip((d[0] for d in cur.description),row)) if row is not None else None
        if old is None or old != expected:
            raise ProcurementConflict('対象工程が変更されました。再確認してください。')
        state=old['status']
        from progress_logistics import STAGES, is_final_link, set_stage, canonical_stage
        if canonical_stage(state) in STAGES and is_final_link(conn,pid):
            sequence=('発注済',)+STAGES
            if target not in sequence or sequence.index(target)>=sequence.index(canonical_stage(state)):
                raise ProcurementConflict('現在より前の物流状態を選択してください。')
            set_stage(conn,pid,target,expected=state,mode=mode)
            conn.commit()
            return
        if state not in STATES or target not in STATES or STATES.index(target)>=STATES.index(state):
            raise ProcurementConflict('現在より前の標準ステータスを指定してください。')
        if old.get('actual_received_date') and STATES.index(target)<STATES.index('納入済'):
            raise ProcurementConflict('実績入荷日が存在します。入荷実績の訂正は別途必要です。')
        if not old.get('is_additional') and active_bulk_number(conn,old['part_id']):
            raise ProcurementConflict('まとめ手配に登録済みです。供給元の整合性を確認してください。')
        linked = False
        for table,sql,args in (
            ('mes_work_order_sources','SELECT 1 FROM mes_work_order_sources WHERE part_id=? AND route_id=?',(old['part_id'],old.get('route_id',0))),
            ('mes_work_order_operation_sources','SELECT 1 FROM mes_work_order_operation_sources WHERE procurement_id=?',(pid,)),
        ):
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone() and conn.execute(sql,args).fetchone():
                linked = True
        if linked:
            # Only the reversible start pair is supported; preserve all later states.
            columns = {r[1] for r in conn.execute('PRAGMA table_info(mes_work_order_operation_sources)')}
            if (state,target) != ('発注済','未手配') or not {'operation_id','procurement_id','source_process_order'} <= columns:
                raise ProcurementConflict('製作指示に接続済みです。関連指示を先に確認してください。')
            from progress_linked_rollback import linked_operation, rollback_linked_start
            from work_order_operations import update_order_operation_state, WorkOrderOperationError
            try:
                _, oid, _, work_state = linked_operation(conn,pid)
                if work_state == '未着手':
                    rollback_linked_start(conn,pid,oid,mode=mode)
                else:
                    update_order_operation_state(conn,oid,'未着手',caller_transaction=True,mode=mode,sync_procurement=True)
            except WorkOrderOperationError as exc:
                raise ProcurementConflict(str(exc)) from exc
            conn.commit()
            return
        conn.execute('UPDATE procurements SET status=?,updated_at=? WHERE id=?',(target,datetime.now().isoformat(timespec='seconds'),pid))
        conn.commit()
    except BaseException:
        conn.rollback(); raise
