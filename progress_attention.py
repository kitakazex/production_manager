"""Read-only attention flags for uniquely linked full-quantity instructions."""
from datetime import date
from progress_quantity_projection import procurement_quantities
from progress_linked_rollback import linked_operation
from work_order_deliveries import delivery_summary, last_operation


def _overdue(value, today):
    try:
        return date.fromisoformat(value) < today
    except (ValueError, TypeError):
        return False


def operation_attention(conn, pid, today):
    """None means unlinked; empty tuple means no detected actual-based issue.

    Flags describe the instruction, never the net shortage of a production order.
    """
    q = procurement_quantities(conn, pid)
    if q is None:
        return None
    p, oid, wid, state = linked_operation(conn, pid)
    completed_on = conn.execute('SELECT completed_on FROM mes_work_order_operations WHERE id=?', (oid,)).fetchone()[0]
    complete = state == '完了' and bool(completed_on)
    flags = []
    if not complete and _overdue(p.get('due_date'), today):
        flags.append('工程納期超過')
    if state == 'トラブル／停止中':
        flags.append('工程停止')
    if complete and q.processed == 0:
        flags.append('完了実績未登録')
    elif complete and q.good < q.instructed:
        flags.append(f'工程良品不足 {q.instructed-q.good}個')
    if q.defective > 0:
        flags.append(f'不良発生 {q.defective}個')
    last = last_operation(conn, wid)
    if last and last[0] == oid:
        due = conn.execute('SELECT required_date FROM mes_work_orders WHERE id=?', (wid,)).fetchone()[0]
        remaining = delivery_summary(conn, wid)['remaining']
        if remaining and _overdue(due, today):
            flags.append(f'納品期限超過 {remaining}個未納')
    return tuple(flags)


def attention_index(conn, ids, today):
    return {pid: operation_attention(conn, pid, today) for pid in set(ids) if pid is not None}


def is_late(label):
    return any(x in label for x in ('納期超過', '期限超過', '目標超過'))


def attention_judgement(flags, legacy, completed=False):
    """Retain planning warnings; suppress obsolete legacy overdue after completion."""
    label, color, problem = legacy
    if flags is None:
        return legacy
    if completed and label in ('納期超過', '未手配', '進行中'):
        label, color, problem = '完了', 'green', False
    if flags:
        labels = list(flags)
        if problem and label not in ('納期超過', '完了') and label not in labels:
            labels.append(label)
        text = ' / '.join(labels)
        return text, 'red' if is_late(text) or '工程停止' in flags else 'darkorange', True
    return label, color, problem
