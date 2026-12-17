"""Read-only quantities for an unambiguous individual procurement operation."""
from dataclasses import dataclass
from progress_linked_rollback import linked_operation
from work_order_operations import WorkOrderOperationError
from work_order_quantities import quantity_totals
from work_order_handoffs import handoff_total, received_total

LABELS = ('指示数量', '加工実績', '良品数量', '不良数量', '引渡済数量', '前工程からの引渡数量')

@dataclass(frozen=True)
class QuantityProjection:
    instructed: int
    processed: int
    good: int
    defective: int
    handed_out: int
    handed_in: int

    def labels(self):
        return dict(zip(LABELS, (f'{v:,} 個' for v in (self.instructed, self.processed, self.good, self.defective, self.handed_out, self.handed_in))))


def procurement_quantities(conn, procurement_id):
    """Unknown link is not a zero actual. Never infer receipt or completion."""
    try:
        p, oid, wid, _ = linked_operation(conn, procurement_id)
    except WorkOrderOperationError:
        return None
    planned = conn.execute('SELECT planned_quantity FROM mes_work_orders WHERE id=?', (wid,)).fetchone()
    required = (p['additional_quantity'],) if p['is_additional'] else conn.execute('SELECT quantity FROM parts WHERE id=?', (p['part_id'],)).fetchone()
    if not planned or not required or type(required[0]) is not int or required[0] <= 0 or planned[0] != required[0]:
        return None
    return QuantityProjection(planned[0], *quantity_totals(conn, oid), handoff_total(conn, oid), received_total(conn, oid))


def quantity_labels(conn, procurement_id):
    facts = procurement_quantities(conn, procurement_id)
    return facts.labels() if facts is not None else dict.fromkeys(LABELS, '未連携')
