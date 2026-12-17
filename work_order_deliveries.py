"""製作指示の成果物の納品・引渡実績。社外委託先からの受入とは異なる。"""
from datetime import date, datetime
from work_order_quantities import quantity_totals, list_quantity_inconsistencies

class WorkOrderDeliveryError(ValueError):
    pass


def create_work_order_delivery_tables(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS mes_work_order_deliveries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        work_order_id INTEGER NOT NULL REFERENCES mes_work_orders(id) ON DELETE RESTRICT,
        delivered_on TEXT NOT NULL,
        delivered_qty INTEGER NOT NULL CHECK(delivered_qty > 0),
        created_at TEXT NOT NULL
    )""")
    columns = {r[1] for r in conn.execute("PRAGMA table_info(mes_work_order_deliveries)")}
    if 'deleted_at' not in columns:
        conn.execute("ALTER TABLE mes_work_order_deliveries ADD COLUMN deleted_at TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mes_work_order_deliveries_order ON mes_work_order_deliveries(work_order_id, id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS mes_work_order_delivery_edit_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        delivery_id INTEGER NOT NULL,
        work_order_id INTEGER NOT NULL,
        old_delivered_on TEXT NOT NULL,
        old_delivered_qty INTEGER NOT NULL,
        new_delivered_on TEXT NOT NULL,
        new_delivered_qty INTEGER NOT NULL,
        edited_at TEXT NOT NULL
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS mes_work_order_delivery_delete_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        delivery_id INTEGER NOT NULL,
        work_order_id INTEGER NOT NULL,
        old_delivered_on TEXT NOT NULL,
        old_delivered_qty INTEGER NOT NULL,
        deleted_at TEXT NOT NULL
    )""")
    conn.commit()


def list_deliveries(conn, work_order_id):
    return conn.execute("""SELECT id, delivered_on, delivered_qty, created_at
        FROM mes_work_order_deliveries WHERE work_order_id=? AND deleted_at IS NULL ORDER BY id""", (work_order_id,)).fetchall()


def delivered_total(conn, work_order_id):
    return conn.execute("SELECT COALESCE(SUM(delivered_qty),0) FROM mes_work_order_deliveries WHERE work_order_id=? AND deleted_at IS NULL", (work_order_id,)).fetchone()[0]


def last_operation(conn, work_order_id):
    return conn.execute("""SELECT id FROM mes_work_order_operations
        WHERE work_order_id=? ORDER BY process_order DESC, id DESC LIMIT 1""", (work_order_id,)).fetchone()


def delivery_summary(conn, work_order_id):
    row = conn.execute("SELECT planned_quantity FROM mes_work_orders WHERE id=?", (work_order_id,)).fetchone()
    if row is None:
        raise WorkOrderDeliveryError('製作指示がありません')
    planned = row[0]
    last = last_operation(conn, work_order_id)
    good = quantity_totals(conn, last[0])[1] if last else 0
    delivered = delivered_total(conn, work_order_id)
    bad = conn.execute("""SELECT COALESCE(SUM(q.defective_qty),0)
        FROM mes_work_order_quantity_records q JOIN mes_work_order_operations o ON o.id=q.operation_id
        WHERE o.work_order_id=? AND q.deleted_at IS NULL""", (work_order_id,)).fetchone()[0]
    state = '未納' if delivered == 0 else ('完納' if delivered >= planned else '分納・残あり')
    if bad:
        state += '・不良あり'
    return {'planned': planned, 'final_good': good, 'delivered': delivered,
            'remaining': max(0, planned-delivered), 'defective_events': bad,
            'status': state}


def register_delivery(conn, work_order_id, delivered_on, delivered_qty, *, close_when_complete=False):
    try:
        if not isinstance(delivered_on, str) or date.fromisoformat(delivered_on).isoformat() != delivered_on:
            raise ValueError
    except ValueError:
        raise WorkOrderDeliveryError('納品日はYYYY-MM-DD形式で入力してください') from None
    if type(delivered_qty) is not int or delivered_qty <= 0:
        raise WorkOrderDeliveryError('納品数量は1以上の整数で入力してください')
    with conn:
        from progress_logistics import require_open_logistics
        require_open_logistics(conn,work_order_id,WorkOrderDeliveryError)
        summary = delivery_summary(conn, work_order_id)
        if last_operation(conn, work_order_id) is None:
            raise WorkOrderDeliveryError('工程が登録されていないため納品できません')
        if list_quantity_inconsistencies(conn, work_order_id):
            raise WorkOrderDeliveryError('工程間の数量実績に矛盾があります。解消してから納品してください')
        after = summary['delivered']+delivered_qty
        if after > summary['planned']:
            raise WorkOrderDeliveryError(f'納品累計が指示数量{summary["planned"]}個を超えます')
        if after > summary['final_good']:
            raise WorkOrderDeliveryError(f'最終工程の良品数{summary["final_good"]}個を超えて納品できません')
        record_id = conn.execute("""INSERT INTO mes_work_order_deliveries
            (work_order_id, delivered_on, delivered_qty, created_at) VALUES (?,?,?,?)""",
            (work_order_id, delivered_on, delivered_qty, datetime.now().isoformat(timespec='seconds'))).lastrowid
        if close_when_complete and after == summary['final_good']:
            from progress_logistics import final_procurement, set_stage
            from procurement_conflicts import ProcurementConflict
            try:
                p = final_procurement(conn, work_order_id)
            except ProcurementConflict:
                p = None  # independent / bulk / legacy split: no inferred route closure
            if p and p['status'] == '発注済' and not conn.execute(
                    "SELECT 1 FROM mes_work_order_operations WHERE work_order_id=? AND (work_state!='完了' OR completed_on IS NULL)", (work_order_id,)).fetchone():
                try:
                    set_stage(conn,p['id'],'納入済',expected=p['status'])
                except ProcurementConflict as exc:
                    raise WorkOrderDeliveryError(str(exc)) from exc
        return record_id


def ensure_final_good_not_below_delivered(conn, operation_id, new_good_total):
    """最終工程の数量実績を訂正・削除するとき、納品済み数量を割り込ませない。"""
    op = conn.execute('SELECT work_order_id FROM mes_work_order_operations WHERE id=?', (operation_id,)).fetchone()
    if not op:
        return
    last = last_operation(conn, op[0])
    if last and last[0] == operation_id:
        qty = delivered_total(conn, op[0])
        if new_good_total < qty:
            raise WorkOrderDeliveryError(f'最終工程の良品を{new_good_total}個にすると納品済み{qty}個を下回ります。先に納品実績の訂正が必要です')


def _validate_delivery_values(delivered_on, delivered_qty):
    try:
        if not isinstance(delivered_on, str) or date.fromisoformat(delivered_on).isoformat() != delivered_on:
            raise ValueError
    except ValueError:
        raise WorkOrderDeliveryError('納品日はYYYY-MM-DD形式で入力してください') from None
    if type(delivered_qty) is not int or delivered_qty <= 0:
        raise WorkOrderDeliveryError('納品数量は1以上の整数で入力してください')


def _current_delivery(conn, delivery_id):
    row = conn.execute("""SELECT id, work_order_id, delivered_on, delivered_qty
        FROM mes_work_order_deliveries WHERE id=? AND deleted_at IS NULL""", (delivery_id,)).fetchone()
    if row is None:
        raise WorkOrderDeliveryError('対象の納品実績がありません（削除済みの可能性があります）')
    return row


def list_delivery_edit_history(conn, delivery_id):
    return conn.execute("""SELECT * FROM mes_work_order_delivery_edit_history
        WHERE delivery_id=? ORDER BY id""", (delivery_id,)).fetchall()


def list_delivery_delete_history(conn, delivery_id):
    return conn.execute("""SELECT * FROM mes_work_order_delivery_delete_history
        WHERE delivery_id=? ORDER BY id""", (delivery_id,)).fetchall()


def update_delivery(conn, delivery_id, delivered_on, delivered_qty):
    """納品実績の訂正。納品集計と完成良品数の整合性を維持して履歴を残す。"""
    _validate_delivery_values(delivered_on, delivered_qty)
    with conn:
        old = _current_delivery(conn, delivery_id)
        from progress_logistics import require_open_logistics
        require_open_logistics(conn,old[1],WorkOrderDeliveryError)
        if (old[2], old[3]) == (delivered_on, delivered_qty):
            return False
        summary = delivery_summary(conn, old[1])
        after = summary['delivered'] - old[3] + delivered_qty
        if after > summary['planned']:
            raise WorkOrderDeliveryError(f'訂正後の納品累計が指示数量{summary["planned"]}個を超えます')
        if after > summary['final_good']:
            raise WorkOrderDeliveryError(f'訂正後の納品累計が最終工程の良品数{summary["final_good"]}個を超えます')
        if list_quantity_inconsistencies(conn, old[1]):
            raise WorkOrderDeliveryError('工程間の数量実績に矛盾があります。解消してから訂正してください')
        now = datetime.now().isoformat(timespec='seconds')
        conn.execute("""INSERT INTO mes_work_order_delivery_edit_history
            (delivery_id, work_order_id, old_delivered_on, old_delivered_qty,
             new_delivered_on, new_delivered_qty, edited_at) VALUES (?,?,?,?,?,?,?)""",
            (old[0], old[1], old[2], old[3], delivered_on, delivered_qty, now))
        conn.execute("""UPDATE mes_work_order_deliveries SET delivered_on=?, delivered_qty=?
            WHERE id=? AND deleted_at IS NULL""", (delivered_on, delivered_qty, delivery_id))
    return True


def delete_delivery(conn, delivery_id):
    """納品実績を論理削除する。原票と削除履歴は保存する。"""
    with conn:
        old = _current_delivery(conn, delivery_id)
        from progress_logistics import require_open_logistics
        require_open_logistics(conn,old[1],WorkOrderDeliveryError)
        now = datetime.now().isoformat(timespec='seconds')
        conn.execute("""INSERT INTO mes_work_order_delivery_delete_history
            (delivery_id, work_order_id, old_delivered_on, old_delivered_qty, deleted_at)
            VALUES (?,?,?,?,?)""", (*old, now))
        conn.execute("""UPDATE mes_work_order_deliveries SET deleted_at=?
            WHERE id=? AND deleted_at IS NULL""", (now, delivery_id))
    return True
