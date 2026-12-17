"""Read-only execution facts for consolidated supply; no allocation is inferred."""
from dataclasses import dataclass
from work_order_deliveries import delivery_summary

@dataclass(frozen=True)
class BulkExecution:
    work_order_id: int
    number: str
    planned: int
    completed: int
    total: int
    operation_states: tuple
    good: int
    delivered: int
    remaining: int
    defective_events: int


def bulk_execution_index(conn):
    rows=conn.execute("""SELECT s.bulk_order_id,w.id,w.work_order_no,w.planned_quantity
        FROM mes_work_order_sources s JOIN mes_work_orders w ON w.id=s.work_order_id
        WHERE s.kind='bulk' AND s.bulk_addition_id IS NULL ORDER BY s.bulk_order_id,w.id""").fetchall()
    result={}
    for bulk_id,wid,number,planned in rows:
        ops=tuple(tuple(r) for r in conn.execute(
            """SELECT process_order,process_name,work_state,completed_on
               FROM mes_work_order_operations WHERE work_order_id=? ORDER BY process_order,id""",(wid,)))
        facts=delivery_summary(conn,wid)
        value=BulkExecution(wid,number,planned,sum(s[2]=='完了' and bool(s[3]) for s in ops),
            len(ops),ops,facts['final_good'],facts['delivered'],facts['remaining'],facts['defective_events'])
        result.setdefault(bulk_id,[]).append(value)
    return result


def bulk_execution_text(number, quantity, entries):
    header=f'{number}（まとめ手配数 {quantity}個）'
    if not entries:
        return header+'／製作指示なし／製番別引当は組立実績で確認'
    labels=[f'{e.number}：工程完了 {e.completed}/{e.total}、良品 {e.good}個、納品 {e.delivered}個、納品残 {e.remaining}個'+(f'、不良累計 {e.defective_events}個' if e.defective_events else '') for e in entries]
    return header+'／'+'；'.join(labels)+'／製番別引当は組立実績で確認'
