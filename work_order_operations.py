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
    from work_order_quantities import available_input_quantity
    return available_input_quantity(conn, step_id) > 0


def update_order_operation_state(conn, step_id, state, completed_on=None, *, caller_transaction=False, mode=None, sync_procurement=False, require_quantity=False):
    if sync_procurement and not caller_transaction:
        if conn.in_transaction:
            raise WorkOrderOperationError('別の更新処理が進行中です。')
        with conn:
            conn.execute('BEGIN IMMEDIATE')
            return update_order_operation_state(conn, step_id, state, completed_on,
                caller_transaction=True, mode=mode, sync_procurement=True, require_quantity=require_quantity)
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
    if state != current[6] or completed_on != current[7]:
        from progress_logistics import require_open_operation
        require_open_operation(conn,step_id,WorkOrderOperationError)
    from progress_rollback_guard import is_rollback
    if is_rollback(current[6], state) and not getattr(mode, 'enabled', False):
        raise WorkOrderOperationError('ステータスの巻き戻しには管理者モードが必要です。')
    linked_rollback_pid = None
    if is_rollback(current[6], state) and state == '未着手':
        # Linked rollback must use the explicit synchronization path.
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mes_work_order_operation_sources'").fetchone():
            link = conn.execute("SELECT procurement_id FROM mes_work_order_operation_sources WHERE operation_id=?", (step_id,)).fetchone()
            if link and link[0] is not None:
                source = conn.execute("SELECT status FROM procurements WHERE id=?", (link[0],)).fetchone()
                if sync_procurement:
                    linked_rollback_pid = link[0]
                elif not source or source[0] != '未手配':
                    raise WorkOrderOperationError('手配連携済み工程は連携訂正が必要です。')
            elif sync_procurement and link:
                raise WorkOrderOperationError('まとめ手配の連携訂正は未対応です。')
    from work_order_quantities import quantity_totals
    from work_order_handoffs import handoff_total
    processed, good, _ = quantity_totals(conn, step_id)
    if require_quantity and state == '完了' and processed <= 0:
        raise WorkOrderOperationError('工程完了には数量実績の登録が必要です。')
    if state == '未着手' and (processed or handoff_total(conn, step_id)):
        raise WorkOrderOperationError('数量実績・引渡実績がある工程は未着手に戻せません')
    if state != '未着手' and current[6] == '未着手' and not order_operation_can_start(conn, step_id):
        raise WorkOrderOperationError('前工程からの引渡実績と処理可能数量が必要です')
    if state != '未着手' and idx > 0:
        from work_order_handoffs import received_total
        if steps[idx-1][6] != '完了' and received_total(conn, step_id) <= 0:
            raise WorkOrderOperationError('先行工程からの引渡実績がありません')
    if state == '未着手' and any(s[6] != '未着手' for s in steps[idx+1:]):
        raise WorkOrderOperationError('後続工程が着手済みのため未着手へ戻せません')
    # 後工程に着手・数量実績があっても、前工程を「着手中」へ戻すのは許可。
    # 数量の訂正は別途、実績と引渡数量の上限で検査する。
    if completed_on and idx > 0 and steps[idx-1][7] and completed_on < steps[idx-1][7]:
        raise WorkOrderOperationError('先行工程より早い完了日は登録できません')
    if completed_on and any(s[7] and completed_on > s[7] for s in steps[idx+1:]):
        raise WorkOrderOperationError('後続工程より遅い完了日は登録できません')
    from contextlib import nullcontext
    if caller_transaction and not conn.in_transaction:
        raise WorkOrderOperationError("更新トランザクションが必要です")
    with (nullcontext() if caller_transaction else conn):
        if linked_rollback_pid is not None:
            from progress_linked_rollback import rollback_linked_start
            rollback_linked_start(conn, linked_rollback_pid, step_id, mode=mode)
        conn.execute('UPDATE mes_work_order_operations SET work_state=?,completed_on=? WHERE id=?',
                     (state,completed_on,step_id))
        if sync_procurement and state in ('着手中', '完了'):
            from progress_reverse_start import sync_execution_start
            sync_execution_start(conn, step_id)
