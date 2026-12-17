"""Procurement lifecycle projection, independent of engineering and fulfilment.
GUI8-C: no new logistics facts are created; legacy stock is not inspection.
"""
from dataclasses import dataclass
from progress_completion import projected_progress
from progress_logistics import PERCENT, label, canonical_stage

@dataclass(frozen=True)
class RouteProgress:
    percent: int | None
    status: str


def convert_engineering(percent):
    if not 0 <= percent <= 100:
        raise ValueError('工程進捗率は0～100の範囲です。')
    return min(69, int(25 + 45 * percent / 100))


def route_progress(rows, completed_ids, status_progress, started_ids):
    rows = sorted(rows, key=lambda r: (r['process_order'], r['id']))
    if not rows:
        return RouteProgress(0, '工程未展開')
    # Logistics belongs to the route, not an intermediate operation.
    final = canonical_stage(rows[-1]['status'])
    if final in PERCENT:
        return RouteProgress(PERCENT[final], label(final))
    if any(r['id'] in started_ids or r['id'] in completed_ids for r in rows):
        engineering = round(sum(projected_progress(status_progress.get(r['status'] or '未手配',0), r['id'] in completed_ids) for r in rows) / len(rows))
        return RouteProgress(convert_engineering(engineering), '全工程完了・納入待ち' if engineering == 100 else '着手中')
    if any(r['status'] not in (None, '', '未手配') for r in rows):
        return RouteProgress(25, '手配済／発注済')
    return RouteProgress(0, '未手配')


def started_procurement_ids(conn):
    # Only unambiguous single links; do not infer state from legacy split instructions.
    from progress_linked_rollback import linked_operation
    from work_order_operations import WorkOrderOperationError
    result = set()
    for (pid,) in conn.execute('''SELECT DISTINCT l.procurement_id
        FROM mes_work_order_operation_sources l JOIN mes_work_order_operations o ON o.id=l.operation_id
        WHERE l.procurement_id IS NOT NULL AND o.work_state!='未着手' '''):
        try:
            _, _, _, state = linked_operation(conn, pid)
        except WorkOrderOperationError:
            continue
        if state != '未着手':
            result.add(pid)
    return result


def route_progress_text(rows, completed_ids, status_progress, started_ids, *, covered=False):
    groups = {}
    for r in rows:
        if covered and not r['is_additional']:
            continue
        groups.setdefault(r['route_id'] or 0, []).append(r)
    out = ['通常：まとめ手配・未連携'] if covered else []
    if not covered and 0 not in groups:
        out.append('通常：0%／工程未展開')
    for route, items in sorted(groups.items()):
        p = route_progress(items, completed_ids, status_progress, started_ids)
        label = '通常' if route == 0 else f'追加(ID:{route})'
        out.append(f'{label}：{p.percent}%／{p.status}' if p.percent is not None else f'{label}：{p.status}')
    return '　'.join(out)


def selected_route_progress(rows, completed_ids, status_progress, started_ids, *, selected_id=None, covered=False):
    """The right-hand bar follows the selected route, not the visible row filter."""
    selected = next((r for r in rows if r['id'] == selected_id), None)
    route = (selected['route_id'] or 0) if selected is not None else 0
    label = '通常' if route == 0 else f'追加(ID:{route})'
    if covered and route == 0:
        return label, RouteProgress(None, 'まとめ手配・未連携')
    items = [r for r in rows if (r['route_id'] or 0) == route]
    return label, route_progress(items, completed_ids, status_progress, started_ids)
