"""Read-only consolidated supply projection for the progress tree.
No synthetic production, procurement or execution records are created.
"""
import json
from bulk_additional_procurement import list_bulk_additions


def bulk_progress_view(conn):
    orders = {}
    for oid, number, part, qty, start, due, route in conn.execute('''
        SELECT id,order_no,part_no,quantity,planned_start,planned_due,route_json
        FROM bulk_procurement_orders o WHERE NOT EXISTS (
            SELECT 1 FROM bulk_procurement_cancellations c WHERE c.bulk_order_id=o.id)
        ORDER BY order_no'''):
        decoded = json.loads(route)
        orders[oid] = dict(id=oid, number=number, part=part, quantity=qty,
                           start=start, due=due, steps=decoded[2] if decoded else [],
                           demands=[], name='', additions=list_bulk_additions(conn,oid))
    covered = {}
    for oid,pid,number,assembly,qty,due,name in conn.execute('''
        SELECT d.bulk_order_id,d.part_id,d.production_no,d.assembly_process,
               d.quantity,d.delivery_deadline,p.part_name
        FROM bulk_procurement_demands d JOIN parts p ON p.id=d.part_id
        ORDER BY d.bulk_order_id,d.production_no,d.assembly_process,d.part_id'''):
        if oid not in orders:
            continue
        order = orders[oid]
        demand = dict(part_id=pid, number=number, assembly=assembly, quantity=qty, due=due)
        order['demands'].append(demand)
        if not order['name']:
            order['name'] = name
        covered[pid] = order
    return list(orders.values()), covered


def filter_supply_focus(rows, bulk_orders, key):
    """Resolve the signed supply-list key without relying on display labels."""
    if key > 0:
        return [row for row in rows if row["part_id"] == key], []
    if key < 0:
        return [], [order for order in bulk_orders if order["id"] == -key]
    return [], []
