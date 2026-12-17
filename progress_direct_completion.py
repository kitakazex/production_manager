"""GUI8-A: explicit completion implies start; no invented start date."""
from work_order_operations import update_order_operation_state, WorkOrderOperationError
from work_order_quantities import register_quantity_record, quantity_totals


def complete_unstarted_operation(conn, step_id, completed_on, actual, *, mode=None, inference_plan=None):
    """Commit start, explicit quantities, optional handoff and completion atomically."""
    if conn.in_transaction:
        raise WorkOrderOperationError('別の更新処理が進行中です。')
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT work_state FROM mes_work_order_operations WHERE id=?', (step_id,)).fetchone()
        if not row or row[0] != '未着手' or quantity_totals(conn, step_id)[0]:
            raise WorkOrderOperationError('工程状態または実績が変更されています。再選択してください。')
        if actual[0] > completed_on:
            raise WorkOrderOperationError('数量実績日は完了日以前にしてください。')
        if inference_plan is not None:
            from progress_inferred_completion import apply_inference
            apply_inference(conn, step_id, actual[1], actual[0], inference_plan, mode=mode)
        update_order_operation_state(conn, step_id, '着手中', caller_transaction=True, mode=mode, sync_procurement=True)
        register_quantity_record(conn, step_id, *actual, caller_transaction=True)
        update_order_operation_state(conn, step_id, '完了', completed_on, caller_transaction=True, mode=mode, sync_procurement=True, require_quantity=True)
