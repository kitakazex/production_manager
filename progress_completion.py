"""GUI5-A: read-only projection of explicit manufacturing completion.

No receipt, stock, quantity or legacy status is created by this projection.
"""
from progress_linked_rollback import linked_operation
from work_order_operations import WorkOrderOperationError
from progress_reverse_start import display_status


def _completed_ids(conn, kinds):
    """Only exact, full-quantity single instructions; preserve legacy splits."""
    result = set()
    ids = conn.execute('''SELECT DISTINCT p.id FROM procurements p
        JOIN mes_work_order_operation_sources l ON l.procurement_id=p.id
        JOIN mes_work_order_operations o ON o.id=l.operation_id
        WHERE p.procurement_type IN ({})
        AND o.work_state='完了' AND o.completed_on IS NOT NULL'''.format(','.join('?' for _ in kinds)), kinds).fetchall()
    for (pid,) in ids:
        try:
            p, oid, wid, state = linked_operation(conn, pid)
        except WorkOrderOperationError:
            continue
        if state != '完了':
            continue
        planned = conn.execute('SELECT planned_quantity FROM mes_work_orders WHERE id=?',(wid,)).fetchone()
        required = (p['additional_quantity'],) if p['is_additional'] else conn.execute('SELECT quantity FROM parts WHERE id=?',(p['part_id'],)).fetchone()
        if planned and required and type(required[0]) is int and required[0] > 0 and planned[0] == required[0]:
            result.add(pid)
    return result


def completed_manufacturing_ids(conn):
    return _completed_ids(conn, ('社内製作', '社外製作'))


def completed_procurement_ids(conn):
    """Explicit completion includes purchasing, without asserting receipt quantities."""
    return _completed_ids(conn, ('社内製作', '社外製作', '部品購入'))


def projected_status(kind, status, completed):
    if completed and kind in ('社内製作','社外製作','部品購入') and status in ('未手配','発注済'):
        return '完了'
    return display_status(kind, status)


def projected_progress(legacy_percent, completed):
    return 100 if completed else legacy_percent


def stored_status(kind, label):
    if label in ('入庫済（確認）','入庫確認済','入庫'): return '入庫済'
    return '発注済' if kind == '社内製作' and label == '手配済' else label
