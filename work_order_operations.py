"""製番から独立したMES製作指示に属する工程。旧part_id工程には触れない。"""
from datetime import date
from manufacturing_flow import STATES, OWNERS


class WorkOrderOperationError(ValueError):
    pass


def create_work_order_operation_tables(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS mes_work_order_operations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        work_order_id INTEGER NOT NULL REFERENCES mes_work_orders(id) ON DELETE RESTRICT,
        process_order INTEGER NOT NULL CHECK(process_order >= 0),
        process_name TEXT NOT NULL,
        owner_kind TEXT NOT NULL CHECK(owner_kind IN ('社内', '社外')),
        owner_name TEXT NOT NULL,
        work_state TEXT NOT NULL DEFAULT '未着手'
            CHECK(work_state IN ('未着手', '着手中', 'トラブル／停止中', '完了')),
        completed_on TEXT,
        UNIQUE(work_order_id, process_order),
        CHECK ((work_state = '完了' AND completed_on IS NOT NULL)
            OR (work_state != '完了' AND completed_on IS NULL))
    )''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_mes_work_order_operations_order ON mes_work_order_operations(work_order_id, process_order)')
    conn.commit()


def list_order_operations(conn, work_order_id):
    return conn.execute('''SELECT id, work_order_id, process_order, process_name,
                           owner_kind, owner_name, work_state, completed_on
                           FROM mes_work_order_operations WHERE work_order_id=?
                           ORDER BY process_order,id''', (work_order_id,)).fetchall()


def register_order_operation(conn, work_order_id, process_order, name, owner_kind, owner_name):
    if not conn.execute('SELECT 1 FROM mes_work_orders WHERE id=?', (work_order_id,)).fetchone():
        raise WorkOrderOperationError('製作指示がありません')
    if type(process_order) is not int or process_order < 0:
        raise WorkOrderOperationError('工程順には0以上の整数を指定してください')
    if not isinstance(name, str) or not name.strip():
        raise WorkOrderOperationError('作業内容を入力してください')
    if owner_kind not in OWNERS or not isinstance(owner_name, str) or not owner_name.strip():
        raise WorkOrderOperationError('担当区分・担当部署／発注先を指定してください')
    if any(r[6] != '未着手' for r in list_order_operations(conn, work_order_id)):
        raise WorkOrderOperationError('作業開始後は工程を追加できません')
    try:
        with conn:
            return conn.execute('''INSERT INTO mes_work_order_operations
                (work_order_id,process_order,process_name,owner_kind,owner_name)
                VALUES (?,?,?,?,?)''', (work_order_id,process_order,name.strip(),owner_kind,owner_name.strip())).lastrowid
    except __import__('sqlite3').IntegrityError as exc:
        if 'UNIQUE constraint failed' in str(exc):
            raise WorkOrderOperationError('同じ工程順が既に登録されています') from None
        raise


def _get_step_context(conn, step_id):
    result = conn.execute('SELECT work_order_id FROM mes_work_order_operations WHERE id=?',(step_id,)).fetchone()
    if not result:
        raise WorkOrderOperationError('工程がありません')
    steps = list_order_operations(conn, result[0])
    index = next(i for i, s in enumerate(steps) if s[0] == step_id)
    return steps, index


def order_operation_can_start(conn, step_id):
    steps, idx = _get_step_context(conn, step_id)
    if idx == 0:
        return True
    previous = steps[idx-1]
    if previous[6] == '完了':
        return True  # 既存の工程完了フローも維持
    from work_order_handoffs import received_total
    from work_order_quantities import quantity_totals
    # 部分着手は「工程間引渡実績」があり、投入可能な良品が残っている場合だけ許す。
    handed = received_total(conn, step_id)
    return handed > quantity_totals(conn, step_id)[0]


def update_order_operation_state(conn, step_id, state, completed_on=None):
    if state not in STATES:
        raise WorkOrderOperationError('工程状態が不正です')
    if (state == '完了') != (completed_on is not None):
        raise WorkOrderOperationError('完了には実績日が必要です（その他の状態では指定できません）')
    if completed_on is not None:
        try:
            if date.fromisoformat(completed_on).isoformat() != completed_on:
                raise ValueError()
        except (ValueError, TypeError):
            raise WorkOrderOperationError('実績日はYYYY-MM-DD形式で指定してください') from None
    steps, idx = _get_step_context(conn, step_id)
    current = steps[idx]
    from work_order_quantities import quantity_totals
    from work_order_handoffs import handoff_total
    processed, good, _ = quantity_totals(conn, step_id)
    if state == '未着手' and (processed or handoff_total(conn, step_id)):
        raise WorkOrderOperationError('数量実績・引渡実績がある工程は未着手に戻せません')
    if state != '未着手' and current[6] == '未着手' and not order_operation_can_start(conn, step_id):
        raise WorkOrderOperationError('前工程の完了または工程間引渡が必要です')
    if state != '未着手' and idx > 0:
        from work_order_handoffs import received_total
        prev = steps[idx-1]
        if prev[6] != '完了' and received_total(conn, step_id) <= 0:
            raise WorkOrderOperationError('先行工程からの引渡実績がありません')
    if state == '未着手' and any(s[6] != '未着手' for s in steps[idx+1:]):
        raise WorkOrderOperationError('後続工程が着手済みのため未着手へ戻せません')
    # 後工程に着手・数量実績があっても、前工程を「着手中」へ戻すのは許可。
    # 数量の訂正は別途、実績と引渡数量の上限で検査する。
    if completed_on and idx > 0 and steps[idx-1][7] and completed_on < steps[idx-1][7]:
        raise WorkOrderOperationError('先行工程より早い完了日は登録できません')
    if completed_on and any(s[7] and completed_on > s[7] for s in steps[idx+1:]):
        raise WorkOrderOperationError('後続工程より遅い完了日は登録できません')
    with conn:
        conn.execute('UPDATE mes_work_order_operations SET work_state=?,completed_on=? WHERE id=?',
                     (state,completed_on,step_id))
