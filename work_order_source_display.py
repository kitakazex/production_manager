"""Read-only source production-number labels for the work-order list."""


def source_production_labels(conn):
    """Resolve explicit links, never infer a production number from part/order names.

    Bulk demand numbers are planned demand references, not allocations.
    """
    demands = {}
    for bulk_id, number in conn.execute('''SELECT DISTINCT bulk_order_id, production_no
            FROM bulk_procurement_demands ORDER BY bulk_order_id, production_no'''):
        if number:
            demands.setdefault(bulk_id, []).append(number)
    labels = {}
    for oid, kind, number, bulk_id, bulk_no in conn.execute('''
        SELECT w.id, s.kind, o.production_no, s.bulk_order_id, b.order_no
        FROM mes_work_orders w
        LEFT JOIN mes_work_order_sources s ON s.work_order_id=w.id
        LEFT JOIN parts p ON p.id=s.part_id
        LEFT JOIN production_orders o ON o.id=p.production_order_id
        LEFT JOIN bulk_procurement_orders b ON b.id=s.bulk_order_id
    '''):
        if kind is None:
            label = '手配元未接続'
        elif kind in ('individual', 'individual_additional'):
            label = number or '指示元製番不明'
        elif kind in ('bulk', 'bulk_additional'):
            if not bulk_no:
                label = 'まとめ製番不明'
            else:
                refs = '、'.join(demands.get(bulk_id, [])) or 'なし'
                label = f'{bulk_no}（要求元：{refs}）'
        else:
            label = '指示元製番不明'
        labels[oid] = label
    return labels
