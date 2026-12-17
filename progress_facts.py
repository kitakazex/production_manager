"""Read-only MES facts, without status decisions or percentage calculation."""
from dataclasses import dataclass
from pathlib import Path
import sqlite3
from progress_diagnostics import _diagnose
from work_order_quantities import quantity_totals
from work_order_handoffs import handoff_total, received_total
from work_order_deliveries import delivered_total, list_deliveries


@dataclass(frozen=True)
class OperationFacts:
    operation_id: int
    work_order_id: int
    process_order: int
    work_state: str
    completed_on: str | None
    instructed: int
    processed: int
    good: int
    defective: int
    handed_out: int
    handed_in: int


@dataclass(frozen=True)
class OrderFacts:
    work_order_id: int
    instructed: int
    delivered: int
    deliveries: tuple
    operations: tuple[OperationFacts, ...]


@dataclass(frozen=True)
class ProcurementFacts:
    procurement_id: int
    part_id: int
    route_id: int
    process_order: int
    procurement_type: str
    legacy_status: str | None
    source_planned_quantity: int | None
    operations: tuple[OperationFacts, ...]
    diagnostic_reasons: tuple[str, ...]

    @property
    def instructed(self):
        return sum(o.instructed for o in self.operations)

    @property
    def remaining_to_instruct(self):
        return None if self.source_planned_quantity is None else self.source_planned_quantity - self.instructed

    @property
    def processed(self):
        return sum(o.processed for o in self.operations)

    @property
    def good(self):
        return sum(o.good for o in self.operations)

    @property
    def defective(self):
        return sum(o.defective for o in self.operations)

    @property
    def handed_out(self):
        return sum(o.handed_out for o in self.operations)

    @property
    def handed_in(self):
        return sum(o.handed_in for o in self.operations)


@dataclass(frozen=True)
class FactsReport:
    procurements: tuple[ProcurementFacts, ...]
    orders: tuple[OrderFacts, ...]
    unlinked_work_order_ids: tuple[int, ...]
    unresolved_operation_ids: tuple[int, ...]
    bulk_work_order_ids: tuple[int, ...]
    bulk_order_ids: tuple[int, ...]


def collect_facts(conn):
    """Caller owns the read transaction; no writes or commits.

    Individual route totals use C2's validated links. Bulk/unlinked orders
    remain observable as orders but are not attributed to demand parts.
    Zero actuals mean zero recorded quantities, not proof of no activity.
    """
    if not conn.in_transaction:
        raise ValueError('A consistent read transaction is required')
    diagnostic = _diagnose(conn)
    operations = {}
    orders = []
    for wid, planned in conn.execute('SELECT id,planned_quantity FROM mes_work_orders ORDER BY id'):
        ops = []
        for oid, seq, state, completed in conn.execute('''SELECT id,process_order,work_state,completed_on
            FROM mes_work_order_operations WHERE work_order_id=? ORDER BY process_order,id''', (wid,)):
            fact = OperationFacts(oid,wid,seq,state,completed,planned,*quantity_totals(conn,oid),
                                  handoff_total(conn,oid),received_total(conn,oid))
            operations[oid] = fact
            ops.append(fact)
        orders.append(OrderFacts(wid,planned,delivered_total(conn,wid),
                                 tuple(tuple(r) for r in list_deliveries(conn,wid)),tuple(ops)))
    rows = {r[0]: tuple(r[1:]) for r in conn.execute('''SELECT p.id,p.procurement_type,p.status,
        CASE WHEN p.is_additional=1 THEN p.additional_quantity
             WHEN EXISTS (SELECT 1 FROM bulk_procurement_demands d WHERE d.part_id=p.part_id) THEN NULL
             ELSE b.quantity END
        FROM procurements p LEFT JOIN parts b ON b.id=p.part_id''')}
    results = []
    for d in diagnostic.procurements:
        typ,status,qty = rows[d.procurement_id]
        if type(qty) is not int or qty <= 0:
            qty = None
        results.append(ProcurementFacts(d.procurement_id,d.part_id,d.route_id,d.process_order,
            typ,status,qty,tuple(operations[o.operation_id] for o in d.operations),d.reasons))
    return FactsReport(tuple(results),tuple(orders),diagnostic.unlinked_work_order_ids,
        diagnostic.unresolved_operation_ids,diagnostic.bulk_work_order_ids,diagnostic.bulk_order_ids)


def collect_database_facts(path: str | Path):
    conn = sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)
    try:
        conn.execute('PRAGMA query_only=ON')
        conn.execute('BEGIN')
        return collect_facts(conn)
    finally:
        conn.close()
