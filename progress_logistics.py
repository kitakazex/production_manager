"""Shared route-level logistics state on the linked final procurement row.
Explicit closure is independent of ordered-quantity fulfilment. No quantity or
receipt date is invented by a status change.
"""
from datetime import datetime
from procurement_conflicts import ProcurementConflict
from progress_linked_rollback import linked_operation
from progress_quantity_projection import procurement_quantities
from work_order_operations import WorkOrderOperationError
from work_order_deliveries import delivery_summary, last_operation
from work_order_quantities import list_quantity_inconsistencies

STAGES = ('納入済', '検査済', '入庫済', '出庫準備', '出庫済')
PERCENT = dict(zip(STAGES, (70,80,85,90,100)))
def canonical_stage(state):
    return '入庫済' if state in ('入庫', '入庫確認済', '入庫済（確認）') else state

def label(state):
    return canonical_stage(state)

def final_procurement(conn, wid):
    last = last_operation(conn,wid)
    if not last:
        raise ProcurementConflict('製作指示に工程がありません。')
    rows = conn.execute('SELECT procurement_id FROM mes_work_order_operation_sources WHERE operation_id=?',(last[0],)).fetchall()
    if len(rows)!=1 or rows[0][0] is None:
        raise ProcurementConflict('単一の個別・補充手配との関連が必要です。')
    pid=rows[0][0]
    try:
        p,oid,actual_wid,_=linked_operation(conn,pid)
    except WorkOrderOperationError as exc:
        raise ProcurementConflict(str(exc)) from exc
    if oid!=last[0] or actual_wid!=wid or procurement_quantities(conn,pid) is None:
        raise ProcurementConflict('全数指示と最終工程の関連が一致しません。')
    ids=[r[0] for r in conn.execute('SELECT id FROM procurements WHERE part_id=? AND route_id=? ORDER BY process_order,id',(p['part_id'],p['route_id']))]
    ops=conn.execute('''SELECT o.id,l.procurement_id FROM mes_work_order_operations o
        LEFT JOIN mes_work_order_operation_sources l ON l.operation_id=o.id
        WHERE o.work_order_id=? ORDER BY o.process_order,o.id''',(wid,)).fetchall()
    if not ids or ids[-1]!=pid or [r[1] for r in ops]!=ids or any(procurement_quantities(conn,r[1]) is None for r in ops):
        raise ProcurementConflict('手配経路と製作指示の全工程の関連が一致しません。')
    return p

def validate_stage(conn,pid,target,*,expected,mode=None):
    """Validate a logistics transition within the caller-owned transaction."""
    if not conn.in_transaction:
        raise ProcurementConflict('更新トランザクションが必要です。')
    try:
        p,oid,wid,_=linked_operation(conn,pid)
    except WorkOrderOperationError as exc:
        raise ProcurementConflict(str(exc)) from exc
    if final_procurement(conn,wid)['id']!=pid or p['status']!=expected:
        raise ProcurementConflict('最終工程または現在の状態が一致しません。再確認してください。')
    old=canonical_stage(p['status'])
    target=canonical_stage(target)
    if old==target: return
    sequence=('発注済',)+STAGES
    if target not in sequence or old not in sequence:
        raise ProcurementConflict('未定義の物流状態です。')
    if sequence.index(target)<sequence.index(old):
        if not getattr(mode,'enabled',False):
            raise ProcurementConflict('物流状態の巻き戻しには管理者モードが必要です。')
        if target=='発注済' and p.get('actual_received_date'):
            raise ProcurementConflict('既存の実績入荷日を確認してください。入荷記録があるため納入前には戻せません。')
    else:
        if conn.execute("SELECT 1 FROM mes_work_order_operations WHERE work_order_id=? AND (work_state!='完了' OR completed_on IS NULL)",(wid,)).fetchone():
            raise ProcurementConflict('全工程を完了してから物流状態を更新してください。')
        facts=delivery_summary(conn,wid)
        if facts['delivered']!=facts['final_good']:
            raise ProcurementConflict('最終工程良品の納品実績が残っています。先に納品数量を確認してください。')
        if list_quantity_inconsistencies(conn,wid):
            raise ProcurementConflict('工程間の数量に矛盾があります。')
        ids=conn.execute('SELECT l.procurement_id FROM mes_work_order_operations o JOIN mes_work_order_operation_sources l ON l.operation_id=o.id WHERE o.work_order_id=? ORDER BY o.process_order,o.id',(wid,)).fetchall()
        quantities=[procurement_quantities(conn,r[0]) for r in ids]
        if any(q is None or q.processed<=0 for q in quantities) or any(q.handed_in<q.processed for q in quantities[1:]):
            raise ProcurementConflict('工程数量実績・引渡実績を確認してください。')


def set_stage(conn,pid,target,*,expected,mode=None):
    validate_stage(conn,pid,target,expected=expected,mode=mode)
    target=canonical_stage(target)
    if target==expected: return
    conn.execute('UPDATE procurements SET status=?,updated_at=? WHERE id=?',(target,datetime.now().isoformat(timespec='seconds'),pid))

def _has_links(conn):
    return all(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone() for name in ('procurements','mes_work_order_operation_sources','mes_work_order_operations'))


def is_final_link(conn,pid):
    if not _has_links(conn) or pid is None: return False
    return bool(conn.execute("""SELECT 1 FROM mes_work_order_operation_sources l
        JOIN mes_work_order_operations o ON o.id=l.operation_id
        WHERE l.procurement_id=? AND NOT EXISTS(SELECT 1 FROM mes_work_order_operations n
        WHERE n.work_order_id=o.work_order_id AND n.process_order>o.process_order)""",(pid,)).fetchone())


def validate_linked_edit(conn,pid,old,target,*,mode=None):
    """Preserve legacy intermediate receipts; new route-only states require a final link."""
    if old==target: return
    new_only=('検査済','入庫確認済','出庫準備')
    if not _has_links(conn) or pid is None:
        if target in new_only: raise ProcurementConflict('製作指示に連携した最終工程で指定してください。')
        return
    final=is_final_link(conn,pid)
    if final and (canonical_stage(old) in STAGES or canonical_stage(target) in STAGES):
        validate_stage(conn,pid,target,expected=old,mode=mode)
    elif target in new_only or old in new_only:
        raise ProcurementConflict('製作指示に連携した最終工程で指定してください。')


def require_open_logistics(conn,wid,error_class):
    """Do not change supporting actuals after declared logistics closure."""
    if not _has_links(conn): return
    last=last_operation(conn,wid)
    if last and conn.execute("""SELECT 1 FROM mes_work_order_operation_sources l JOIN procurements p ON p.id=l.procurement_id
        WHERE l.operation_id=? AND p.status IN (?,?,?,?,?,?)
        AND (p.status IN ('検査済','入庫済','入庫確認済','出庫準備') OR NOT EXISTS(
            SELECT 1 FROM mes_work_order_operations o WHERE o.work_order_id=? AND o.work_state!='完了'))""",(last[0],*STAGES,'入庫確認済',wid)).fetchone():
        raise error_class('納入済以降です。管理者モードで物流状態を納入待ちへ戻してから実績・工程状態を訂正してください。')


def require_open_operation(conn,oid,error_class):
    row=conn.execute('SELECT work_order_id FROM mes_work_order_operations WHERE id=?',(oid,)).fetchone()
    if row: require_open_logistics(conn,row[0],error_class)
