"""Explicit work order corrections, preserving source and execution facts."""
from work_orders import WorkOrderError
from work_order_sources import SourceKey, read_source
from work_order_issue import issued_quantity, _day


def order_snapshot(conn, oid):
    row = conn.execute('SELECT * FROM mes_work_orders WHERE id=?', (oid,)).fetchone()
    if row is None:
        raise WorkOrderError('製作指示が存在しません。')
    return tuple(row)


def has_execution(conn, oid):
    checks = [
        ('mes_work_order_operations', "work_order_id=? AND (work_state<>'未着手' OR completed_on IS NOT NULL)"),
        ('mes_work_order_quantity_records', 'operation_id IN (SELECT id FROM mes_work_order_operations WHERE work_order_id=?)'),
        ('mes_work_order_handoffs', 'from_operation_id IN (SELECT id FROM mes_work_order_operations WHERE work_order_id=?)'),
        ('mes_work_order_deliveries', 'work_order_id=?'),
    ]
    return any(conn.execute(f'SELECT 1 FROM {table} WHERE {where} LIMIT 1', (oid,)).fetchone() for table, where in checks)


def quantity_limit(conn, oid):
    """Current supply limit including this order's own allocation; None for standalone."""
    row = conn.execute('SELECT planned_quantity FROM mes_work_orders WHERE id=?', (oid,)).fetchone()
    if row is None:
        raise WorkOrderError('製作指示が存在しません。')
    source = conn.execute('SELECT kind,part_id,route_id,bulk_order_id,bulk_addition_id FROM mes_work_order_sources WHERE work_order_id=?', (oid,)).fetchone()
    if source is None:
        return None
    kind, part, route, bulk, addition = source
    key = SourceKey(kind, part if kind.startswith('individual') else (addition if kind=='bulk_additional' else bulk), route)
    return read_source(conn,key)['quantity'] - issued_quantity(conn,key) + row[0]


def _begin(conn):
    if conn.in_transaction:
        raise WorkOrderError('別の更新処理が進行中です。')
    conn.execute('BEGIN IMMEDIATE')


def update_order(conn, oid, expected, number, quantity, required, notes):
    if not number.strip() or type(quantity) is not int or quantity <= 0:
        raise WorkOrderError('製作指示番号・指示数量を確認してください。')
    required = _day(required)
    _begin(conn)
    try:
        if order_snapshot(conn, oid) != expected:
            raise WorkOrderError('製作指示が変更されました。再確認してください。')
        old_qty = conn.execute('SELECT planned_quantity FROM mes_work_orders WHERE id=?',(oid,)).fetchone()[0]
        if quantity != old_qty:
            if has_execution(conn, oid):
                raise WorkOrderError('進行・実績があるため指示数量の変更は未対応です。備考・必要日等は変更できます。')
            limit = quantity_limit(conn, oid)
            if limit is not None and quantity > limit:
                raise WorkOrderError(f'手配数量の上限（この指示に対して {limit} 個）を超えています。')
        conn.execute('UPDATE mes_work_orders SET work_order_no=?,planned_quantity=?,required_date=?,notes=? WHERE id=?', (number.strip(),quantity,required,notes,oid))
        conn.commit()
    except BaseException:
        conn.rollback(); raise


def delete_order(conn, oid, expected):
    _begin(conn)
    try:
        if order_snapshot(conn, oid) != expected:
            raise WorkOrderError('製作指示が変更されました。再確認してください。')
        if has_execution(conn, oid):
            raise WorkOrderError('進行・実績（削除済み実績を含む）が存在するため、製作指示の削除はできません。')
        conn.execute('DELETE FROM mes_work_order_operation_sources WHERE operation_id IN (SELECT id FROM mes_work_order_operations WHERE work_order_id=?)',(oid,))
        conn.execute('DELETE FROM mes_work_order_operations WHERE work_order_id=?',(oid,))
        conn.execute('DELETE FROM mes_work_order_sources WHERE work_order_id=?',(oid,))
        conn.execute('DELETE FROM mes_work_orders WHERE id=?',(oid,))
        conn.commit()
    except BaseException:
        conn.rollback(); raise
