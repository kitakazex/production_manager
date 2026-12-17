"""MES製作指示の工程間引渡し。成果物の最終納品とは別実績。"""
from datetime import date, datetime


class WorkOrderHandoffError(ValueError):
    pass


def create_work_order_handoff_tables(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS mes_work_order_handoffs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        from_operation_id INTEGER NOT NULL REFERENCES mes_work_order_operations(id) ON DELETE RESTRICT,
        to_operation_id INTEGER NOT NULL REFERENCES mes_work_order_operations(id) ON DELETE RESTRICT,
        handed_on TEXT NOT NULL,
        handed_qty INTEGER NOT NULL CHECK(handed_qty > 0),
        created_at TEXT NOT NULL
    )''')
    columns = {row[1] for row in conn.execute('PRAGMA table_info(mes_work_order_handoffs)')}
    if 'deleted_at' not in columns:
        conn.execute('ALTER TABLE mes_work_order_handoffs ADD COLUMN deleted_at TEXT')
    conn.execute('''CREATE TABLE IF NOT EXISTS mes_work_order_handoff_edit_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT, handoff_id INTEGER NOT NULL,
        from_operation_id INTEGER NOT NULL, old_handed_on TEXT NOT NULL,
        old_handed_qty INTEGER NOT NULL, new_handed_on TEXT NOT NULL,
        new_handed_qty INTEGER NOT NULL, edited_at TEXT NOT NULL)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS mes_work_order_handoff_delete_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT, handoff_id INTEGER NOT NULL,
        from_operation_id INTEGER NOT NULL, old_handed_on TEXT NOT NULL,
        old_handed_qty INTEGER NOT NULL, deleted_at TEXT NOT NULL)''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_mes_handoffs_from ON mes_work_order_handoffs(from_operation_id,id)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_mes_handoffs_to ON mes_work_order_handoffs(to_operation_id,id)')
    conn.commit()


def next_operation(conn, operation_id):
    op = conn.execute('SELECT work_order_id,process_order FROM mes_work_order_operations WHERE id=?', (operation_id,)).fetchone()
    if op is None:
        raise WorkOrderHandoffError('対象工程がありません')
    return conn.execute('''SELECT id FROM mes_work_order_operations
        WHERE work_order_id=? AND process_order>? ORDER BY process_order,id LIMIT 1''', op).fetchone()


def handoff_total(conn, from_operation_id):
    return conn.execute('SELECT COALESCE(SUM(handed_qty),0) FROM mes_work_order_handoffs WHERE from_operation_id=? AND deleted_at IS NULL',
                        (from_operation_id,)).fetchone()[0]


def received_total(conn, to_operation_id):
    return conn.execute('SELECT COALESCE(SUM(handed_qty),0) FROM mes_work_order_handoffs WHERE to_operation_id=? AND deleted_at IS NULL',
                        (to_operation_id,)).fetchone()[0]


def list_handoffs(conn, from_operation_id):
    return conn.execute('''SELECT id,handed_on,handed_qty,to_operation_id FROM mes_work_order_handoffs
        WHERE from_operation_id=? AND deleted_at IS NULL ORDER BY id''', (from_operation_id,)).fetchall()


def register_handoff(conn, from_operation_id, handed_on, handed_qty, *, caller_transaction=False):
    from contextlib import nullcontext
    if caller_transaction and not conn.in_transaction:
        raise WorkOrderHandoffError("更新トランザクションが必要です")
    from work_order_quantities import quantity_totals
    try:
        if not isinstance(handed_on, str) or date.fromisoformat(handed_on).isoformat() != handed_on:
            raise ValueError
    except ValueError:
        raise WorkOrderHandoffError('引渡日はYYYY-MM-DD形式で指定してください') from None
    if type(handed_qty) is not int or handed_qty <= 0:
        raise WorkOrderHandoffError('引渡数量には1以上の整数を指定してください')
    with (nullcontext() if caller_transaction else conn):
        from progress_logistics import require_open_operation
        require_open_operation(conn,from_operation_id,WorkOrderHandoffError)
        nxt = next_operation(conn, from_operation_id)
        if nxt is None:
            raise WorkOrderHandoffError('後続工程がありません。最終成果物の引渡しは納品実績から登録してください')
        good = quantity_totals(conn, from_operation_id)[1]
        already = handoff_total(conn, from_operation_id)
        from work_order_quantities import quantity_totals
        consumed = quantity_totals(conn, nxt[0])[0]
        if already + handed_qty < consumed:
            raise WorkOrderHandoffError(
                f'後続工程には既に{consumed}個の処理実績があります。'
                '工程間引渡の累計が処理済み数量を下回る登録はできません')
        if already + handed_qty > good:
            raise WorkOrderHandoffError(f'引渡累計が当工程の良品数{good}個を超えます（引渡済{already}個）')
        return conn.execute('''INSERT INTO mes_work_order_handoffs
            (from_operation_id,to_operation_id,handed_on,handed_qty,created_at) VALUES (?,?,?,?,?)''',
            (from_operation_id, nxt[0], handed_on, handed_qty,
             datetime.now().isoformat(timespec='seconds'))).lastrowid


def operation_display_state(conn, operation_id, work_state, planned_qty):
    """保存状態は変更せず、作業状態に部分引渡の情報を付加する。"""
    handed = handoff_total(conn, operation_id)
    if handed > 0 and handed < planned_qty:
        return f'{work_state}／分納・残あり'
    if handed >= planned_qty and handed > 0:
        return f'{work_state}／全数引渡済'
    return work_state


def _handoff_record(conn, record_id):
    row = conn.execute("""SELECT id,from_operation_id,to_operation_id,handed_on,handed_qty
        FROM mes_work_order_handoffs WHERE id=? AND deleted_at IS NULL""", (record_id,)).fetchone()
    if row is None:
        raise WorkOrderHandoffError('対象の引渡実績がありません（削除済みの可能性があります）')
    return row


def _check_handoff_change(conn, row, new_total):
    from work_order_quantities import quantity_totals
    produced = quantity_totals(conn, row[1])[1]
    consumed = quantity_totals(conn, row[2])[0]
    if new_total > produced:
        raise WorkOrderHandoffError(f'引渡累計{new_total}個は、前工程の良品{produced}個を超えます')
    if new_total < consumed:
        raise WorkOrderHandoffError(
            f'変更できません。後工程では{consumed}個処理済みです。引渡累計を{new_total}個にはできません')


def update_handoff(conn, record_id, handed_on, handed_qty):
    _validate_handoff_values(handed_on, handed_qty)
    with conn:
        row = _handoff_record(conn, record_id)
        from progress_logistics import require_open_operation
        require_open_operation(conn,row[1],WorkOrderHandoffError)
        new_total = handoff_total(conn, row[1]) - row[4] + handed_qty
        _check_handoff_change(conn, row, new_total)
        if (handed_on, handed_qty) == (row[3], row[4]):
            return False
        timestamp = datetime.now().isoformat(timespec='seconds')
        conn.execute("""INSERT INTO mes_work_order_handoff_edit_history
            (handoff_id,from_operation_id,old_handed_on,old_handed_qty,new_handed_on,new_handed_qty,edited_at)
            VALUES (?,?,?,?,?,?,?)""",
            (row[0],row[1],row[3],row[4],handed_on,handed_qty,timestamp))
        conn.execute('UPDATE mes_work_order_handoffs SET handed_on=?,handed_qty=? WHERE id=?',
                     (handed_on,handed_qty,record_id))
    return True


def delete_handoff(conn, record_id):
    with conn:
        row = _handoff_record(conn, record_id)
        from progress_logistics import require_open_operation
        require_open_operation(conn,row[1],WorkOrderHandoffError)
        new_total = handoff_total(conn, row[1]) - row[4]
        _check_handoff_change(conn, row, new_total)
        timestamp = datetime.now().isoformat(timespec='seconds')
        conn.execute("""INSERT INTO mes_work_order_handoff_delete_history
            (handoff_id,from_operation_id,old_handed_on,old_handed_qty,deleted_at)
            VALUES (?,?,?,?,?)""", (row[0],row[1],row[3],row[4],timestamp))
        conn.execute('UPDATE mes_work_order_handoffs SET deleted_at=? WHERE id=?', (timestamp, record_id))
    return True


def _validate_handoff_values(handed_on, handed_qty):
    try:
        if not isinstance(handed_on, str) or date.fromisoformat(handed_on).isoformat() != handed_on:
            raise ValueError
    except ValueError:
        raise WorkOrderHandoffError('引渡日はYYYY-MM-DD形式で指定してください') from None
    if type(handed_qty) is not int or handed_qty <= 0:
        raise WorkOrderHandoffError('引渡数量には1以上の整数を指定してください')
