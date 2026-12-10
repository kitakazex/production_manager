"""Confirmed, scoped deletion of a work order and its dependent records."""
from work_orders import WorkOrderError
from work_order_management import _begin

# Children before parents; audit rows have no foreign keys but must not be orphaned.
_OP = 'SELECT id FROM mes_work_order_operations WHERE work_order_id=?'
_TABLES = (
    ('数量訂正履歴','mes_work_order_quantity_edit_history',f'operation_id IN ({_OP})'),
    ('数量削除履歴','mes_work_order_quantity_delete_history',f'operation_id IN ({_OP})'),
    ('引渡訂正履歴','mes_work_order_handoff_edit_history',f'from_operation_id IN ({_OP})'),
    ('引渡削除履歴','mes_work_order_handoff_delete_history',f'from_operation_id IN ({_OP})'),
    ('納品訂正履歴','mes_work_order_delivery_edit_history','work_order_id=?'),
    ('納品削除履歴','mes_work_order_delivery_delete_history','work_order_id=?'),
    ('数量実績（削除済み含む）','mes_work_order_quantity_records',f'operation_id IN ({_OP})'),
    ('工程間引渡（削除済み含む）','mes_work_order_handoffs',f'from_operation_id IN ({_OP})'),
    ('納品実績（削除済み含む）','mes_work_order_deliveries','work_order_id=?'),
    ('工程と手配の関連','mes_work_order_operation_sources',f'operation_id IN ({_OP})'),
    ('指示工程','mes_work_order_operations','work_order_id=?'),
    ('手配元との関連','mes_work_order_sources','work_order_id=?'),
    ('製作指示','mes_work_orders','id=?'),
)


def deletion_snapshot(conn, oid):
    if not conn.execute('SELECT 1 FROM mes_work_orders WHERE id=?',(oid,)).fetchone():
        raise WorkOrderError('製作指示が存在しません。')
    if conn.execute(f'''SELECT 1 FROM mes_work_order_handoffs
        WHERE (from_operation_id IN ({_OP})) != (to_operation_id IN ({_OP}))''',(oid,oid)).fetchone():
        raise WorkOrderError('他の製作指示への引渡関連が存在します。削除できません。')
    return tuple((label, table, where, tuple(tuple(r) for r in conn.execute(
        f'SELECT * FROM {table} WHERE {where} ORDER BY rowid',(oid,))))
        for label,table,where in _TABLES)


def admin_delete_order(conn, oid, expected, *, mode, confirmed=False):
    if not mode.enabled or confirmed is not True:
        raise WorkOrderError('管理者モードでの明示的な削除確認が必要です。')
    _begin(conn)
    try:
        if deletion_snapshot(conn,oid) != expected:
            raise WorkOrderError('関連情報が変更されました。削除範囲を再確認してください。')
        for _,table,where,_ in expected:
            conn.execute(f'DELETE FROM {table} WHERE {where}',(oid,))
        if conn.execute('PRAGMA foreign_key_check').fetchone():
            raise WorkOrderError('DBの関連情報に不整合があります。削除を取り消しました。')
        conn.commit()
    except BaseException:
        conn.rollback(); raise
