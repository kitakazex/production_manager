"""Read-only procurement display projection shared by GUI and workbook."""
from common_progress_master import STATUS_PROGRESS
from progress_completion import completed_procurement_ids, projected_status, projected_progress
from progress_attention import attention_judgement, attention_index
from progress_procurement_route import route_progress_text, started_procurement_ids, selected_route_progress
from progress_quantity_projection import quantity_labels
from progress_delivery_projection import delivery_labels
from bulk_progress_view import bulk_progress_view


def planning_judgement(row, completed, today):
    """Same planning judgement previously used by the procurement GUI."""
    if completed and row['procurement_type'] == '社内製作':
        return '完了'
    target = row['target_completion_date'] or row['target_issue_start_date']
    if not row['due_date']:
        return '納期未設定'
    if row['status'] != '出庫済' and row['due_date'] < today.isoformat():
        return '納期超過'
    if target and row['due_date'] > target:
        return '目標超過'
    return '正常'


def display_judgement(row, completed, flags, today):
    label = planning_judgement(row, completed, today)
    return attention_judgement(flags, (label, 'green', label not in ('完了','正常')), completed)[0]


def requires_attention(row, label):
    return not (label == '完了' or (label == '正常' and row['status'] != '未手配'))


def snapshot_projection(conn, today):
    """One record per source step and part. Never invent or update execution facts."""
    cur = conn.execute('''SELECT pr.*, po.parts_completion_date AS target_completion_date,
        po.parts_issue_start_date AS target_issue_start_date
        FROM procurements pr JOIN parts pt ON pt.id=pr.part_id
        JOIN production_orders po ON po.id=pt.production_order_id''')
    columns = [d[0] for d in cur.description]
    grouped = {}
    for record in cur:
        r = dict(zip(columns, record))
        grouped.setdefault(r['part_id'], []).append(r)
    completed = completed_procurement_ids(conn)
    started = started_procurement_ids(conn)
    _, covered = bulk_progress_view(conn)
    flags = attention_index(conn, (r['id'] for rows in grouped.values() for r in rows
                                 if not (r['part_id'] in covered and not r['is_additional'])), today)
    step_data, part_data = {}, {}
    for (pid,) in conn.execute('SELECT id FROM parts'):
        rows = grouped.get(pid, [])
        cover = covered.get(pid)
        part_data[pid] = {
            '手配進捗／状態': route_progress_text(rows, completed, STATUS_PROGRESS, started, covered=bool(cover)),
            '供給元まとめ製番': cover['number'] if cover else '',
        }
        # All normal rows of covered demands remain reference rows, not actuals.
        for r in rows:
            linked_bulk = bool(cover and not r['is_additional'])
            _, route = selected_route_progress(rows, completed, STATUS_PROGRESS, started,
                                                selected_id=r['id'], covered=bool(cover))
            is_complete = r['id'] in completed
            label = 'まとめ手配参照' if linked_bulk else display_judgement(r, is_complete, flags.get(r['id']), today)
            step_data[r['id']] = {
                '状態': 'まとめ手配参照' if linked_bulk else projected_status(r['procurement_type'], r['status'], is_complete),
                '進捗率': None if linked_bulk else projected_progress(STATUS_PROGRESS.get(r['status'] or '未手配',0), is_complete),
                '判定': label,
                '手配進捗率': route.percent,
                '手配進捗状態': route.status,
                '供給元まとめ製番': cover['number'] if linked_bulk else '',
                '要対応': not linked_bulk and requires_attention(r,label),
                **quantity_labels(conn,r['id']),
                **delivery_labels(conn,r['id']),
            }
    return step_data, part_data


def procurement_import_frame(frame):
    """A workbook's display status is not an input; keep only registered status."""
    if '登録状態' in frame.columns:
        return frame.drop(columns=['状態','ステータス'], errors='ignore')
    return frame
