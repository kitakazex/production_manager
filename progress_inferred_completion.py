"""Explicitly confirmed backward supply inference for direct completion.
Never bypass the ordinary start/quantity guards; create only missing supply.
"""
from dataclasses import dataclass
from datetime import date
from work_order_operations import WorkOrderOperationError, update_order_operation_state, _get_step_context
from work_order_quantities import quantity_totals, register_quantity_record, available_input_quantity
from work_order_handoffs import handoff_total, received_total, register_handoff


@dataclass(frozen=True)
class InferredStep:
    operation_id: int
    sequence: int
    name: str
    process: int
    handoff: int
    complete: bool
    start: bool


def completion_limit(conn, step_id):
    steps, idx = _get_step_context(conn, step_id)
    planned = conn.execute('SELECT planned_quantity FROM mes_work_orders WHERE id=?', (steps[idx][1],)).fetchone()[0]
    # Existing defects reduce the maximum provable supply; completed/stopped predecessors
    # cannot be assumed to have produced additional items.
    ceiling = planned
    for op in steps[:idx]:
        processed, good, bad = quantity_totals(conn, op[0])
        if op[6] in ('完了', 'トラブル／停止中'):
            ceiling = min(ceiling, good)
        else:
            ceiling = min(ceiling, max(0, ceiling - processed) + good, planned - bad)
    return max(0, ceiling - quantity_totals(conn, step_id)[0])


def plan_inference(conn, step_id, qty, day):
    if type(qty) is not int or qty <= 0:
        raise WorkOrderOperationError('処理数量は1以上の整数にしてください。')
    try:
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError
    except (ValueError, TypeError):
        raise WorkOrderOperationError('実績日はYYYY-MM-DD形式で指定してください。') from None
    steps, idx = _get_step_context(conn, step_id)
    if steps[idx][6] != '未着手' or quantity_totals(conn, step_id)[0]:
        raise WorkOrderOperationError('見なし補完は実績未登録の未着手工程の直接完了に限ります。')
    planned = conn.execute('SELECT planned_quantity FROM mes_work_orders WHERE id=?', (steps[idx][1],)).fetchone()[0]
    if qty > planned:
        raise WorkOrderOperationError('指示数量を超えます。')
    needed = qty
    result = []
    for i in range(idx-1, -1, -1):
        op = steps[i]
        oid = op[0]
        processed, good, bad = quantity_totals(conn, oid)
        handed = handoff_total(conn, oid)
        received = received_total(conn, steps[i+1][0])
        if handed != received or handed > good or quantity_totals(conn, steps[i+1][0])[0] > handed:
            raise WorkOrderOperationError('既存の工程間実績に矛盾があります。個別に訂正してください。')
        delta_hand = max(0, needed - handed)
        delta_good = max(0, handed + delta_hand - good)
        if delta_hand:
            if op[6] == 'トラブル／停止中' or (op[6] == '完了' and delta_good):
                raise WorkOrderOperationError('停止中または完了済み前工程の不足は見なし補完できません。')
            if processed + delta_good > planned or (op[6] == '未着手' and processed):
                raise WorkOrderOperationError('前工程の既存実績・不良と両立しません。')
            if op[7] and op[7] > day:
                raise WorkOrderOperationError('前工程の完了日より前の見なし引渡はできません。')
            if conn.execute('SELECT 1 FROM mes_work_order_quantity_records WHERE operation_id=? AND deleted_at IS NULL AND recorded_on>?', (oid, day)).fetchone():
                raise WorkOrderOperationError('前工程に報告日より後の実績があります。')
            result.append(InferredStep(oid, op[2], op[3], delta_good, delta_hand,
                op[6] != '完了' and processed + delta_good == planned,
                op[6] == '未着手'))
        needed = processed + delta_good
    return tuple(reversed(result))


def inference_label(conn, kind, record_id):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mes_inferred_completion_records'").fetchone():
        return ''
    row = conn.execute('SELECT source_operation_id, report_on FROM mes_inferred_completion_records WHERE kind=? AND record_id=?', (kind, record_id)).fetchone()
    return f'見なし補完の登録履歴：根拠工程ID {row[0]}／報告日 {row[1]}（実際の日付は未確認）' if row else ''


def apply_inference(conn, step_id, qty, day, expected, *, mode=None):
    if not conn.in_transaction:
        raise WorkOrderOperationError('更新トランザクションが必要です。')
    plan = plan_inference(conn, step_id, qty, day)
    if plan != expected:
        raise WorkOrderOperationError('前工程の状況が変更されました。再選択してください。')
    conn.execute('''CREATE TABLE IF NOT EXISTS mes_inferred_completion_records (
        kind TEXT NOT NULL, record_id INTEGER NOT NULL, source_operation_id INTEGER NOT NULL,
        report_on TEXT NOT NULL, PRIMARY KEY(kind, record_id))''')
    def mark(kind, rid):
        conn.execute('INSERT INTO mes_inferred_completion_records VALUES (?,?,?,?)', (kind, rid, step_id, day))
    for op in plan:
        if op.start:
            update_order_operation_state(conn, op.operation_id, '着手中', caller_transaction=True, mode=mode, sync_procurement=True)
        if op.process:
            rid = register_quantity_record(conn, op.operation_id, day, op.process, op.process, 0, caller_transaction=True)
            mark('quantity', rid)
        if op.handoff:
            rid = register_handoff(conn, op.operation_id, day, op.handoff, caller_transaction=True)
            mark('handoff', rid)
        if op.complete:
            update_order_operation_state(conn, op.operation_id, '完了', day, caller_transaction=True, mode=mode, sync_procurement=True, require_quantity=True)
            # Operation provenance is keyed by operation ID; never overwrites prior history.
            conn.execute('INSERT OR IGNORE INTO mes_inferred_completion_records VALUES (?,?,?,?)', ('completion', op.operation_id, step_id, day))
