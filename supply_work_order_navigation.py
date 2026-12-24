"""Read-only navigation by demand and route identity, never by part number."""
from dataclasses import dataclass
from procurement_conflicts import active_bulk_number

@dataclass(frozen=True)
class WorkOrderTarget:
    work_order_id: int
    operation_id: int | None
    route_id: int
    number: str
    quantity: int

    @property
    def label(self):
        route = '通常' if not self.route_id else f'追加(ID:{self.route_id})'
        return f'{route} / {self.number}（指示 {self.quantity}個）'


def route_is_linked(conn, part_id, route_id):
    return bool(conn.execute('SELECT 1 FROM mes_work_order_sources WHERE part_id=? AND route_id=?',
                             (part_id, route_id)).fetchone())


def work_order_targets(conn, part_id, procurement_id=None):
    """For a step, only exact operation links; for a demand, select the last step."""
    if procurement_id is not None:
        row = conn.execute('SELECT part_id,route_id FROM procurements WHERE id=?',(procurement_id,)).fetchone()
        if row is None or row[0] != part_id:
            return ()
        route = row[1]
    else:
        route = None
    covered = bool(active_bulk_number(conn, part_id))
    result = []
    for wid, rid, number, qty in conn.execute(
            """SELECT s.work_order_id,s.route_id,w.work_order_no,w.planned_quantity
               FROM mes_work_order_sources s JOIN mes_work_orders w ON w.id=s.work_order_id
               WHERE s.part_id=? AND s.kind IN ('individual','individual_additional')
               ORDER BY s.route_id,s.work_order_id""", (part_id,)):
        if (covered and rid == 0) or (route is not None and rid != route):
            continue
        if procurement_id is not None:
            ops = conn.execute("""SELECT o.id FROM mes_work_order_operations o
                     JOIN mes_work_order_operation_sources l ON l.operation_id=o.id
                     WHERE o.work_order_id=? AND l.procurement_id=?""",(wid,procurement_id)).fetchall()
            if len(ops) != 1:
                continue
            op = ops[0]
        else:
            op = conn.execute('SELECT id FROM mes_work_order_operations WHERE work_order_id=? ORDER BY process_order DESC,id DESC LIMIT 1',(wid,)).fetchone()
        result.append(WorkOrderTarget(wid,op[0] if op else None,rid,number,qty))
    return tuple(result)
