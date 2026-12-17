"""製作指示の工程別数量実績。訂正・論理削除を記録し、工程間整合性を維持する。"""
from datetime import date, datetime


class WorkOrderQuantityError(ValueError):
    pass


def create_work_order_quantity_tables(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS mes_work_order_quantity_records (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        operation_id INTEGER NOT NULL REFERENCES mes_work_order_operations(id) ON DELETE RESTRICT,
        recorded_on TEXT NOT NULL,
        processed_qty INTEGER NOT NULL CHECK (processed_qty > 0),
        good_qty INTEGER NOT NULL CHECK (good_qty >= 0),
        defective_qty INTEGER NOT NULL CHECK (defective_qty >= 0),
        created_at TEXT NOT NULL,
        CHECK (processed_qty = good_qty + defective_qty)
    )""")
    # 既存DBへの非破壊的な列追加（旧データは削除扱いにならない）。
    columns = {r[1] for r in conn.execute("PRAGMA table_info(mes_work_order_quantity_records)")}
    if 'deleted_at' not in columns:
        conn.execute("ALTER TABLE mes_work_order_quantity_records ADD COLUMN deleted_at TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mes_work_order_quantity_records_op ON mes_work_order_quantity_records(operation_id, id)")
    conn.execute("""CREATE TABLE IF NOT EXISTS mes_work_order_quantity_edit_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        quantity_record_id INTEGER NOT NULL,
        operation_id INTEGER NOT NULL,
        old_recorded_on TEXT NOT NULL,
        old_processed_qty INTEGER NOT NULL,
        old_good_qty INTEGER NOT NULL,
        old_defective_qty INTEGER NOT NULL,
        new_recorded_on TEXT NOT NULL,
        new_processed_qty INTEGER NOT NULL,
        new_good_qty INTEGER NOT NULL,
        new_defective_qty INTEGER NOT NULL,
        edited_at TEXT NOT NULL
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS mes_work_order_quantity_delete_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        quantity_record_id INTEGER NOT NULL,
        operation_id INTEGER NOT NULL,
        old_recorded_on TEXT NOT NULL,
        old_processed_qty INTEGER NOT NULL,
        old_good_qty INTEGER NOT NULL,
        old_defective_qty INTEGER NOT NULL,
        deleted_at TEXT NOT NULL
    )""")
    conn.commit()


def list_quantity_delete_history(conn, record_id):
    return conn.execute("""SELECT * FROM mes_work_order_quantity_delete_history
        WHERE quantity_record_id=? ORDER BY id""", (record_id,)).fetchall()


def list_quantity_edit_history(conn, record_id):
    return conn.execute("""SELECT * FROM mes_work_order_quantity_edit_history
        WHERE quantity_record_id=? ORDER BY id""", (record_id,)).fetchall()


def list_quantity_records(conn, operation_id):
    return conn.execute("""SELECT id, operation_id, recorded_on, processed_qty, good_qty,
                          defective_qty, created_at FROM mes_work_order_quantity_records
                          WHERE operation_id=? AND deleted_at IS NULL ORDER BY id""", (operation_id,)).fetchall()


def quantity_totals(conn, operation_id):
    row = conn.execute("""SELECT COALESCE(SUM(processed_qty),0), COALESCE(SUM(good_qty),0),
                          COALESCE(SUM(defective_qty),0) FROM mes_work_order_quantity_records
                          WHERE operation_id=? AND deleted_at IS NULL""", (operation_id,)).fetchone()
    return tuple(row)


def preceding_operation(conn, operation_id):
    """工程順で直前の工程を求める（工程番号は連番でなくてよい）。"""
    return conn.execute("""SELECT p.id, p.process_order
        FROM mes_work_order_operations AS p
        JOIN mes_work_order_operations AS current
          ON current.work_order_id = p.work_order_id
        WHERE current.id = ? AND p.process_order < current.process_order
        ORDER BY p.process_order DESC LIMIT 1""", (operation_id,)).fetchone()


def available_input_quantity(conn, operation_id):
    """この工程で追加処理できる上限。先頭工程は指示数量、後続は前工程良品数と実引渡数の小さい方。

    既存の実績を自動修正しない。矛盾がある場合は負の残量を返す。
    """
    op = conn.execute("""SELECT w.planned_quantity FROM mes_work_order_operations AS o
        JOIN mes_work_orders AS w ON w.id = o.work_order_id
        WHERE o.id = ?""", (operation_id,)).fetchone()
    if op is None:
        raise WorkOrderQuantityError('対象工程がありません')
    prev = preceding_operation(conn, operation_id)
    ceiling = quantity_totals(conn, prev[0])[1] if prev else op[0]
    if prev:
        from work_order_handoffs import received_total
        ceiling = min(ceiling, received_total(conn, operation_id))
    # 全工程に対して製作指示数量の上限も維持する
    ceiling = min(ceiling, op[0])
    return ceiling - quantity_totals(conn, operation_id)[0]


def list_quantity_inconsistencies(conn, work_order_id):
    """既存データの工程間数量矛盾を検出し、変更せずに報告する。"""
    steps = conn.execute("""SELECT id, process_order, process_name FROM mes_work_order_operations
        WHERE work_order_id=? ORDER BY process_order, id""", (work_order_id,)).fetchall()
    conflicts = []
    for previous, current in zip(steps, steps[1:]):
        allowed = quantity_totals(conn, previous[0])[1]
        actual = quantity_totals(conn, current[0])[0]
        if actual > allowed:
            conflicts.append((previous[1], current[1], allowed, actual))
    return conflicts


def register_quantity_record(conn, operation_id, recorded_on, processed_qty, good_qty, defective_qty, handoff_qty=0, *, caller_transaction=False):
    from contextlib import nullcontext
    if caller_transaction and not conn.in_transaction:
        raise WorkOrderQuantityError("更新トランザクションが必要です")
    op = conn.execute("""SELECT o.id, o.work_state, w.planned_quantity
                         FROM mes_work_order_operations o
                         JOIN mes_work_orders w ON w.id=o.work_order_id
                         WHERE o.id=?""", (operation_id,)).fetchone()
    if op is None:
        raise WorkOrderQuantityError('対象工程がありません')
    if op[1] == '未着手':
        raise WorkOrderQuantityError('未着手の工程に数量実績は登録できません')
    try:
        if not isinstance(recorded_on, str) or date.fromisoformat(recorded_on).isoformat() != recorded_on:
            raise ValueError
    except ValueError:
        raise WorkOrderQuantityError('実績日はYYYY-MM-DD形式で指定してください') from None
    if any(type(x) is not int for x in (processed_qty, good_qty, defective_qty)):
        raise WorkOrderQuantityError('数量には整数を指定してください')
    if processed_qty <= 0 or good_qty < 0 or defective_qty < 0:
        raise WorkOrderQuantityError('処理数は1以上、良品数と不良数は0以上にしてください')
    if processed_qty != good_qty + defective_qty:
        raise WorkOrderQuantityError('処理数は良品数と不良数の合計にしてください')
    if type(handoff_qty) is not int or handoff_qty < 0:
        raise WorkOrderQuantityError('同時引渡数量は0以上の整数で指定してください')
    with (nullcontext() if caller_transaction else conn):
        from progress_logistics import require_open_operation
        require_open_operation(conn,operation_id,WorkOrderQuantityError)
        current = quantity_totals(conn, operation_id)[0]
        if current + processed_qty > op[2]:
            raise WorkOrderQuantityError('累計処理数が製作指示数量を超えます（再加工の再投入は未対応）')
        previous = preceding_operation(conn, operation_id)
        if previous is not None:
            allowed = quantity_totals(conn, previous[0])[1]
            from work_order_handoffs import received_total
            allowed = min(allowed, received_total(conn, operation_id))
            if current + processed_qty > allowed:
                raise WorkOrderQuantityError(
                    f'登録できません。前工程（{previous[1]}）の累計良品数は{allowed}個、'
                    f'当工程の累計処理数は{current}個です。'
                    f'今回の処理数{processed_qty}個を加えると上限を超えます。'
                    '（工程間の引渡し・再投入は未対応）')
        if handoff_qty:
            from work_order_handoffs import next_operation, handoff_total
            if next_operation(conn, operation_id) is None:
                raise WorkOrderQuantityError('最終工程からの引渡しは納品実績で登録してください')
            available_handoff = quantity_totals(conn, operation_id)[1] + good_qty - handoff_total(conn, operation_id)
            if handoff_qty > available_handoff:
                raise WorkOrderQuantityError(f'今回の引渡数は、良品の引渡可能数量{available_handoff}個を超えます')
        record_id = conn.execute("""INSERT INTO mes_work_order_quantity_records
                    (operation_id, recorded_on, processed_qty, good_qty, defective_qty, created_at)
                    VALUES (?,?,?,?,?,?)""",
                    (operation_id, recorded_on, processed_qty, good_qty, defective_qty,
                     datetime.now().isoformat(timespec='seconds'))).lastrowid
        if handoff_qty:
            from work_order_handoffs import register_handoff, WorkOrderHandoffError
            try:
                register_handoff(conn, operation_id, recorded_on, handoff_qty, caller_transaction=caller_transaction)
            except WorkOrderHandoffError as exc:
                raise WorkOrderQuantityError(str(exc)) from None
        return record_id


def update_quantity_record(conn, record_id, recorded_on, processed_qty, good_qty, defective_qty):
    """実績を訂正。前後の工程との整合性と履歴を同一トランザクションで保つ。"""
    old = conn.execute("""SELECT id,operation_id,recorded_on,processed_qty,good_qty,defective_qty
        FROM mes_work_order_quantity_records WHERE id=? AND deleted_at IS NULL""", (record_id,)).fetchone()
    if old is None:
        raise WorkOrderQuantityError('訂正対象の数量実績がありません')
    try:
        if not isinstance(recorded_on, str) or date.fromisoformat(recorded_on).isoformat() != recorded_on:
            raise ValueError
    except ValueError:
        raise WorkOrderQuantityError('実績日はYYYY-MM-DD形式で指定してください') from None
    if any(type(x) is not int for x in (processed_qty, good_qty, defective_qty)):
        raise WorkOrderQuantityError('数量には整数を指定してください')
    if processed_qty <= 0 or good_qty < 0 or defective_qty < 0:
        raise WorkOrderQuantityError('処理数は1以上、良品数と不良数は0以上にしてください')
    if processed_qty != good_qty + defective_qty:
        raise WorkOrderQuantityError('処理数は良品数と不良数の合計にしてください')

    op_id = old[1]
    from progress_logistics import require_open_operation
    require_open_operation(conn,op_id,WorkOrderQuantityError)
    order = conn.execute("""SELECT w.planned_quantity, o.work_order_id, o.process_order
        FROM mes_work_order_operations o JOIN mes_work_orders w ON w.id=o.work_order_id
        WHERE o.id=?""", (op_id,)).fetchone()
    if order is None:
        raise WorkOrderQuantityError('対象工程がありません')
    other_processed = quantity_totals(conn, op_id)[0] - old[3]
    new_processed_total = other_processed + processed_qty
    if new_processed_total > order[0]:
        raise WorkOrderQuantityError('訂正後の累計処理数が製作指示数量を超えます')
    prev = preceding_operation(conn, op_id)
    if prev is not None:
        allowed = quantity_totals(conn, prev[0])[1]
        from work_order_handoffs import received_total
        handed = received_total(conn, op_id)
        if handed:
            allowed = min(allowed, handed)
        else:
            prev_state = conn.execute('SELECT work_state FROM mes_work_order_operations WHERE id=?', (prev[0],)).fetchone()[0]
            if prev_state != '完了':
                allowed = 0
        if new_processed_total > allowed:
            raise WorkOrderQuantityError(f'訂正できません。前工程の良品{allowed}個より当工程の処理累計{new_processed_total}個が多くなります')
    next_op = conn.execute("""SELECT id, process_order FROM mes_work_order_operations
        WHERE work_order_id=? AND process_order>? ORDER BY process_order,id LIMIT 1""",
        (order[1], order[2])).fetchone()
    new_good_total = quantity_totals(conn, op_id)[1] - old[4] + good_qty
    from work_order_handoffs import handoff_total
    handed_out = handoff_total(conn, op_id)
    if new_good_total < handed_out:
        raise WorkOrderQuantityError(f'訂正できません。次工程へ{handed_out}個引渡済みです')
    if next_op is not None:
        next_processed = quantity_totals(conn, next_op[0])[0]
        if next_processed > new_good_total:
            raise WorkOrderQuantityError(
                f'訂正できません。次工程（{next_op[1]}）で既に{next_processed}個を処理しており、'
                f'訂正後の当工程良品{new_good_total}個を超えます')
    # 完成済みとして引き渡した数量を、後から実績訂正で消してはならない。
    from work_order_deliveries import ensure_final_good_not_below_delivered, WorkOrderDeliveryError
    try:
        ensure_final_good_not_below_delivered(conn, op_id, new_good_total)
    except WorkOrderDeliveryError as exc:
        raise WorkOrderQuantityError(str(exc)) from None
    if (recorded_on,processed_qty,good_qty,defective_qty) == tuple(old[2:6]):
        return False
    with conn:
        conn.execute("""INSERT INTO mes_work_order_quantity_edit_history (
            quantity_record_id,operation_id,old_recorded_on,old_processed_qty,
            old_good_qty,old_defective_qty,new_recorded_on,new_processed_qty,
            new_good_qty,new_defective_qty,edited_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (record_id,op_id,*old[2:6],recorded_on,processed_qty,good_qty,defective_qty,
             datetime.now().isoformat(timespec='seconds')))
        conn.execute("""UPDATE mes_work_order_quantity_records SET
            recorded_on=?,processed_qty=?,good_qty=?,defective_qty=? WHERE id=?""",
            (recorded_on,processed_qty,good_qty,defective_qty,record_id))
    return True


def delete_quantity_record(conn, record_id):
    """数量実績を論理削除。次工程の投入済み数を割り込む削除は拒否する。

    原票と削除日時を保持し、通常の一覧・数量集計からのみ除外する。
    """
    with conn:
        old = conn.execute("""SELECT id, operation_id, recorded_on, processed_qty, good_qty,
                                   defective_qty FROM mes_work_order_quantity_records
                              WHERE id=? AND deleted_at IS NULL""", (record_id,)).fetchone()
        if old is None:
            raise WorkOrderQuantityError('削除対象の数量実績がありません（削除済みの可能性があります）')
        from progress_logistics import require_open_operation
        require_open_operation(conn,old[1],WorkOrderQuantityError)
        op = conn.execute("""SELECT work_order_id, process_order FROM mes_work_order_operations
                              WHERE id=?""", (old[1],)).fetchone()
        if op is None:
            raise WorkOrderQuantityError('対象工程がありません')
        next_op = conn.execute("""SELECT id, process_order FROM mes_work_order_operations
            WHERE work_order_id=? AND process_order>? ORDER BY process_order,id LIMIT 1""",
            (op[0], op[1])).fetchone()
        new_good_total = quantity_totals(conn, old[1])[1] - old[4]
        from work_order_handoffs import handoff_total
        handed_out = handoff_total(conn, old[1])
        if new_good_total < handed_out:
            raise WorkOrderQuantityError(f'削除できません。次工程へ{handed_out}個引渡済みです')
        if next_op is not None:
            next_processed = quantity_totals(conn, next_op[0])[0]
            if next_processed > new_good_total:
                raise WorkOrderQuantityError(
                    f'削除できません。次工程（{next_op[1]}）で既に{next_processed}個を処理しており、'
                    f'削除後の当工程良品{new_good_total}個を超えます。'
                    '先に後続工程の実績を訂正してください')
        from work_order_deliveries import ensure_final_good_not_below_delivered, WorkOrderDeliveryError
        try:
            ensure_final_good_not_below_delivered(conn, old[1], new_good_total)
        except WorkOrderDeliveryError as exc:
            raise WorkOrderQuantityError(str(exc)) from None
        timestamp = datetime.now().isoformat(timespec='seconds')
        conn.execute("""INSERT INTO mes_work_order_quantity_delete_history
            (quantity_record_id,operation_id,old_recorded_on,old_processed_qty,
             old_good_qty,old_defective_qty,deleted_at) VALUES (?,?,?,?,?,?,?)""",
            (*old, timestamp))
        conn.execute("""UPDATE mes_work_order_quantity_records SET deleted_at=?
            WHERE id=? AND deleted_at IS NULL""", (timestamp, record_id))
    return True
