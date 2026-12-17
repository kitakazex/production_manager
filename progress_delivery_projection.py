"""Read-only delivery facts for the final operation of a single full issue."""
from progress_quantity_projection import procurement_quantities
from progress_linked_rollback import linked_operation
from work_order_deliveries import delivery_summary, last_operation

LABELS = ('納品累計', '未納数量', '納品状態')


def delivery_labels(conn, procurement_id):
    if procurement_quantities(conn, procurement_id) is None:
        return dict.fromkeys(LABELS, '未連携')
    _, oid, wid, _ = linked_operation(conn, procurement_id)
    last = last_operation(conn, wid)
    if not last or last[0] != oid:
        return dict.fromkeys(LABELS, '対象外（最終工程）')
    facts = delivery_summary(conn, wid)
    return dict(zip(LABELS, (f'{facts["delivered"]:,} 個', f'{facts["remaining"]:,} 個', facts['status'])))
