"""Read-only legacy compatibility diagnostics; never decide current progress."""
from dataclasses import dataclass
from pathlib import Path
import sqlite3
from progress_compatibility import CompatibilityInspection, inspect_legacy_status
from procurement_types import owner_kind


@dataclass(frozen=True)
class OperationEvidence:
    operation_id: int
    work_order_id: int
    work_state: str
    completed_on: str | None
    planned_quantity: int
    quantity_record_count: int


@dataclass(frozen=True)
class ProcurementDiagnostic:
    procurement_id: int
    part_id: int
    route_id: int
    process_order: int
    compatibility: CompatibilityInspection
    actual_received_date: str | None
    operations: tuple[OperationEvidence, ...]
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class DiagnosticReport:
    procurements: tuple[ProcurementDiagnostic, ...]
    unlinked_work_order_ids: tuple[int, ...]
    unresolved_operation_ids: tuple[int, ...]
    bulk_work_order_ids: tuple[int, ...]
    bulk_order_ids: tuple[int, ...]


def diagnose_database(path: str | Path) -> DiagnosticReport:
    """Open an existing DB read-only; use one consistent read transaction.

    Bulk routes are explicitly reported outside this legacy-row diagnosis.
    Missing schema raises SQLite error; no schema creation or repair.
    """
    uri = Path(path).resolve().as_uri() + '?mode=ro'
    conn = sqlite3.connect(uri, uri=True)
    try:
        conn.execute('PRAGMA query_only=ON')
        conn.execute('BEGIN')
        return _diagnose(conn)
    finally:
        conn.close()


def _diagnose(conn):
    rows = conn.execute('''SELECT id,part_id,route_id,process_order,procurement_type,
        status,actual_received_date FROM procurements ORDER BY id''').fetchall()
    by_id = {r[0]: r for r in rows}
    evidence = {pid: [] for pid in by_id}
    unresolved = []
    for opid, wid, state, completed, qty, count, pid, seq, kind, part, route, actual_seq, owner in conn.execute('''
        SELECT o.id,o.work_order_id,o.work_state,o.completed_on,w.planned_quantity,
          (SELECT count(*) FROM mes_work_order_quantity_records q WHERE q.operation_id=o.id AND q.deleted_at IS NULL),
          l.procurement_id,l.source_process_order,s.kind,s.part_id,s.route_id,o.process_order,o.owner_kind
        FROM mes_work_order_operations o JOIN mes_work_orders w ON w.id=o.work_order_id
        LEFT JOIN mes_work_order_operation_sources l ON l.operation_id=o.id
        LEFT JOIN mes_work_order_sources s ON s.work_order_id=w.id ORDER BY o.id'''):
        if kind in ('bulk','bulk_additional') and pid is None and seq == actual_seq:
            continue
        row = by_id.get(pid)
        if (row is None or kind not in ('individual','individual_additional')
                or (part,route,seq) != (row[1],row[2],row[3]) or actual_seq != seq
                or (kind == 'individual') != (route == 0)):
            unresolved.append(opid)
            continue
        info = inspect_legacy_status(row[4],row[5])
        if info.procurement_type.state == 'canonical' and owner != owner_kind(row[4]):
            unresolved.append(opid)
            continue
        evidence[pid].append(OperationEvidence(opid,wid,state,completed,qty,count))
    results = []
    for pid,part,route,seq,typ,status,received in rows:
        info = inspect_legacy_status(typ,status)
        ops = tuple(evidence[pid])
        reasons = list(info.reasons)
        if not ops:
            reasons.append('no_linked_operation')
        if status == '未手配' and ops:
            reasons.append('legacy_unarranged_with_issued_operation')
        if status == '未手配' and any(o.work_state != '未着手' or o.quantity_record_count for o in ops):
            reasons.append('legacy_unarranged_with_work_evidence')
        if status == '未手配' and received:
            reasons.append('legacy_unarranged_with_received_date')
        results.append(ProcurementDiagnostic(pid,part,route,seq,info,received,ops,tuple(reasons)))
    def ids(sql):
        return tuple(r[0] for r in conn.execute(sql))
    return DiagnosticReport(tuple(results),ids('''SELECT w.id FROM mes_work_orders w LEFT JOIN mes_work_order_sources s ON s.work_order_id=w.id WHERE s.work_order_id IS NULL ORDER BY w.id'''),tuple(unresolved),ids("SELECT work_order_id FROM mes_work_order_sources WHERE kind IN ('bulk','bulk_additional') ORDER BY work_order_id"),ids('SELECT id FROM bulk_procurement_orders ORDER BY id'))
