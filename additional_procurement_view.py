"""Read-only quantities and labels for independent additional routes."""

def additional_quantities(conn):
    result = {}
    for pid, route, low, high in conn.execute('''SELECT part_id, route_id,
        MIN(additional_quantity), MAX(additional_quantity) FROM procurements
        WHERE is_additional=1 GROUP BY part_id, route_id'''):
        if low != high or low is None:
            result[pid] = None
        elif pid not in result or result[pid] is not None:
            result[pid] = result.get(pid, 0) + low
    return result


def additional_label(row):
    if not row['is_additional']:
        return '通常'
    return f'追加 / {row["additional_quantity"]}個'


def additional_detail(row):
    if not row['is_additional']:
        return ''
    return (f'{additional_label(row)}\n内部識別ID：{row["route_id"]}\n理由：{row["reason"]}\n'
            f'起案者：{row["proposer"]}\n承認者：{row["approver"]}\n備考：{row["remarks"] or ""}')
