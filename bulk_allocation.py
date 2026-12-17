"""Explicit allocation of delivered ordinary bulk supply to individual demand."""
from datetime import datetime

class AllocationError(ValueError):
    pass


def ensure_allocation_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS bulk_allocations(
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      bulk_order_id INTEGER NOT NULL REFERENCES bulk_procurement_orders(id) ON DELETE RESTRICT,
      work_order_id INTEGER NOT NULL REFERENCES mes_work_orders(id) ON DELETE RESTRICT,
      part_id INTEGER NOT NULL REFERENCES parts(id) ON DELETE RESTRICT,
      quantity INTEGER NOT NULL CHECK(typeof(quantity)='integer' AND quantity>0),
      created_at TEXT NOT NULL,
      cancelled_at TEXT,
      cancel_reason TEXT
    )""")
    conn.execute('CREATE INDEX IF NOT EXISTS idx_bulk_allocation_part ON bulk_allocations(part_id,cancelled_at)')
    # Preserve history, even when callers temporarily disable foreign-key enforcement.
    triggers={
    'bulk_allocation_delete_order':"""BEFORE DELETE ON mes_work_orders WHEN EXISTS(SELECT 1 FROM bulk_allocations WHERE work_order_id=OLD.id)
       BEGIN SELECT RAISE(ABORT,'引当履歴のある製作指示は削除できません。'); END""",
    'bulk_allocation_delete_part':"""BEFORE DELETE ON parts WHEN EXISTS(SELECT 1 FROM bulk_allocations WHERE part_id=OLD.id)
       BEGIN SELECT RAISE(ABORT,'引当履歴のある部品は削除できません。'); END""",
    'bulk_allocation_delete_demand':"""BEFORE DELETE ON bulk_procurement_demands WHEN EXISTS(SELECT 1 FROM bulk_allocations WHERE part_id=OLD.part_id AND bulk_order_id=OLD.bulk_order_id)
       BEGIN SELECT RAISE(ABORT,'引当履歴のあるまとめ手配の構成変更・取消は未対応です。'); END""",
    'bulk_allocation_qty_part':"""BEFORE UPDATE OF quantity,production_order_id,part_no ON parts WHEN EXISTS(SELECT 1 FROM bulk_allocations WHERE part_id=OLD.id) AND (NEW.quantity!=OLD.quantity OR NEW.production_order_id!=OLD.production_order_id OR NEW.part_no!=OLD.part_no)
       BEGIN SELECT RAISE(ABORT,'引当履歴のある部品の識別・数量の変更は未対応です。'); END""",
    'bulk_allocation_delivery_update':"""BEFORE UPDATE OF delivered_qty,deleted_at,work_order_id ON mes_work_order_deliveries
      WHEN (SELECT COALESCE(SUM(quantity),0) FROM bulk_allocations WHERE work_order_id=OLD.work_order_id AND cancelled_at IS NULL)>
      ((SELECT COALESCE(SUM(delivered_qty),0) FROM mes_work_order_deliveries WHERE work_order_id=OLD.work_order_id AND deleted_at IS NULL)
        - CASE WHEN OLD.deleted_at IS NULL THEN OLD.delivered_qty ELSE 0 END
        + CASE WHEN NEW.deleted_at IS NULL AND NEW.work_order_id=OLD.work_order_id THEN NEW.delivered_qty ELSE 0 END)
      BEGIN SELECT RAISE(ABORT,'引当済み数量を下回る納品実績の訂正・削除はできません。'); END""",
    'bulk_allocation_delivery_delete':"""BEFORE DELETE ON mes_work_order_deliveries
      WHEN (SELECT COALESCE(SUM(quantity),0) FROM bulk_allocations WHERE work_order_id=OLD.work_order_id AND cancelled_at IS NULL)>
      ((SELECT COALESCE(SUM(delivered_qty),0) FROM mes_work_order_deliveries WHERE work_order_id=OLD.work_order_id AND deleted_at IS NULL)
        - CASE WHEN OLD.deleted_at IS NULL THEN OLD.delivered_qty ELSE 0 END)
      BEGIN SELECT RAISE(ABORT,'引当済み数量を下回る納品実績の削除はできません。'); END""",
    'bulk_allocation_source_update':"""BEFORE UPDATE OF bulk_order_id,kind,bulk_addition_id,part_id,route_id ON mes_work_order_sources
      WHEN EXISTS(SELECT 1 FROM bulk_allocations WHERE work_order_id=OLD.work_order_id)
      BEGIN SELECT RAISE(ABORT,'引当履歴のある製作指示の供給元は変更できません。'); END""",
    'bulk_allocation_demand_update':"""BEFORE UPDATE ON bulk_procurement_demands WHEN EXISTS(SELECT 1 FROM bulk_allocations WHERE part_id=OLD.part_id AND bulk_order_id=OLD.bulk_order_id)
      BEGIN SELECT RAISE(ABORT,'引当履歴のある要求関連の変更は未対応です。'); END""",
    'bulk_allocation_order_delete':"""BEFORE DELETE ON production_orders WHEN EXISTS(SELECT 1 FROM parts p JOIN bulk_allocations a ON a.part_id=p.id WHERE p.production_order_id=OLD.id)
      BEGIN SELECT RAISE(ABORT,'引当履歴のある生産計画は削除できません。'); END""",
    'bulk_allocation_order_identity':"""BEFORE UPDATE OF series,production_no,assembly_process ON production_orders
      WHEN (NEW.series!=OLD.series OR NEW.production_no!=OLD.production_no OR NEW.assembly_process!=OLD.assembly_process) AND EXISTS(SELECT 1 FROM parts p JOIN bulk_allocations a ON a.part_id=p.id WHERE p.production_order_id=OLD.id)
      BEGIN SELECT RAISE(ABORT,'引当履歴のある生産計画の識別変更は未対応です。'); END""",
    'bulk_allocation_source_delete':"""BEFORE DELETE ON mes_work_order_sources WHEN EXISTS(SELECT 1 FROM bulk_allocations WHERE work_order_id=OLD.work_order_id)
      BEGIN SELECT RAISE(ABORT,'引当履歴のある製作指示の供給元は削除できません。'); END""",
    'bulk_allocation_cancel_complete':"""BEFORE UPDATE OF cancelled_at ON bulk_allocations
      WHEN OLD.cancelled_at IS NULL AND NEW.cancelled_at IS NOT NULL AND EXISTS(
        SELECT 1 FROM parts p JOIN production_orders o ON o.id=p.production_order_id WHERE p.id=OLD.part_id AND o.state='完了')
      BEGIN SELECT RAISE(ABORT,'先に対象の組立完了を巻き戻してください。'); END"""
    }
    for name,body in triggers.items(): conn.execute(f'CREATE TRIGGER IF NOT EXISTS {name} {body}')
    conn.commit()


def allocation_index(conn):
    return {r[0]:r[1] for r in conn.execute('SELECT part_id,SUM(quantity) FROM bulk_allocations WHERE cancelled_at IS NULL GROUP BY part_id')}


def allocation_snapshot(conn, bulk_id):
    order=conn.execute("""SELECT order_no,part_no,quantity FROM bulk_procurement_orders
       WHERE id=? AND NOT EXISTS(SELECT 1 FROM bulk_procurement_cancellations WHERE bulk_order_id=?)""",(bulk_id,bulk_id)).fetchone()
    if not order: raise AllocationError('有効なまとめ手配が見つかりません。')
    sources=[]
    for wid,no,qty in conn.execute("""SELECT w.id,w.work_order_no,w.planned_quantity FROM mes_work_order_sources s
       JOIN mes_work_orders w ON w.id=s.work_order_id WHERE s.kind='bulk' AND s.bulk_order_id=? AND s.bulk_addition_id IS NULL ORDER BY w.id""",(bulk_id,)):
        delivered=conn.execute('SELECT COALESCE(SUM(delivered_qty),0) FROM mes_work_order_deliveries WHERE work_order_id=? AND deleted_at IS NULL',(wid,)).fetchone()[0]
        allocated=conn.execute('SELECT COALESCE(SUM(quantity),0) FROM bulk_allocations WHERE work_order_id=? AND cancelled_at IS NULL',(wid,)).fetchone()[0]
        sources.append((wid,no,qty,delivered,allocated))
    demands=[]
    for pid,no,assembly,qty,current_qty in conn.execute("""SELECT d.part_id,d.production_no,d.assembly_process,d.quantity,p.quantity FROM bulk_procurement_demands d
       JOIN parts p ON p.id=d.part_id WHERE d.bulk_order_id=? ORDER BY d.production_no,d.assembly_process,d.part_id""",(bulk_id,)):
        allocated=conn.execute('SELECT COALESCE(SUM(quantity),0) FROM bulk_allocations WHERE part_id=? AND cancelled_at IS NULL',(pid,)).fetchone()[0]
        demands.append((pid,no,assembly,qty,current_qty,allocated))
    return (tuple(order),tuple(sources),tuple(demands))


def register_allocation(conn, bulk_id, work_id, part_id, qty, *, expected):
    if type(qty) is not int or qty<=0: raise AllocationError('引当数量は1以上の整数を入力してください。')
    if conn.in_transaction: raise AllocationError('別の更新処理が進行中です。')
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        current=allocation_snapshot(conn,bulk_id)
        if current!=expected: raise AllocationError('納品・引当・要求の状況が変更されました。再確認してください。')
        src=next((r for r in current[1] if r[0]==work_id),None)
        dst=next((r for r in current[2] if r[0]==part_id),None)
        if not src or not dst: raise AllocationError('供給元または要求元が見つかりません。')
        if dst[3]!=dst[4]: raise AllocationError('登録時と現在の要求数量が異なります。計画を確認してください。')
        if not conn.execute("""SELECT 1 FROM bulk_procurement_demands d JOIN parts p ON p.id=d.part_id
           JOIN production_orders o ON o.id=p.production_order_id
           JOIN bulk_procurement_orders b ON b.id=d.bulk_order_id
           WHERE d.bulk_order_id=? AND d.part_id=? AND d.production_no=o.production_no
             AND d.assembly_process=o.assembly_process AND p.part_no=b.part_no""",(bulk_id,part_id)).fetchone():
            raise AllocationError('登録時と現在の要求元が一致しません。計画を確認してください。')
        if qty>src[3]-src[4]: raise AllocationError('未引当の納品数量を超えています。')
        if qty>dst[3]-dst[5]: raise AllocationError('要求元の未引当数量を超えています。')
        row=conn.execute("""INSERT INTO bulk_allocations(bulk_order_id,work_order_id,part_id,quantity,created_at)
           VALUES(?,?,?,?,?)""",(bulk_id,work_id,part_id,qty,datetime.now().isoformat(timespec='seconds')))
        return row.lastrowid


def cancel_allocation(conn, alloc_id, *, expected, reason, mode):
    if not getattr(mode,'enabled',False): raise AllocationError('引当の取消には管理者モードが必要です。')
    if not reason or not reason.strip(): raise AllocationError('取消理由を入力してください。')
    if conn.in_transaction: raise AllocationError('別の更新処理が進行中です。')
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        row=conn.execute('SELECT bulk_order_id,work_order_id,part_id,quantity,created_at FROM bulk_allocations WHERE id=? AND cancelled_at IS NULL',(alloc_id,)).fetchone()
        if row is None or tuple(row)!=tuple(expected): raise AllocationError('引当が変更されています。再確認してください。')
        conn.execute('UPDATE bulk_allocations SET cancelled_at=?,cancel_reason=? WHERE id=?',
           (datetime.now().isoformat(timespec='seconds'),reason.strip(),alloc_id))
