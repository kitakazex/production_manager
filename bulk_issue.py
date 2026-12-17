"""Quantity-based issue records against explicit bulk allocations."""
from datetime import date,datetime
from bulk_allocation import AllocationError

def ensure_bulk_issue_schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS bulk_allocation_issues (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      allocation_id INTEGER NOT NULL REFERENCES bulk_allocations(id) ON DELETE RESTRICT,
      issued_on TEXT NOT NULL,
      quantity INTEGER NOT NULL CHECK(typeof(quantity)='integer' AND quantity>0),
      created_at TEXT NOT NULL,
      cancelled_at TEXT,
      cancel_reason TEXT)""")
    conn.execute('CREATE INDEX IF NOT EXISTS idx_bulk_issue_allocation ON bulk_allocation_issues(allocation_id,cancelled_at)')
    conn.execute("""CREATE TRIGGER IF NOT EXISTS bulk_issue_allocation_cancel BEFORE UPDATE OF cancelled_at ON bulk_allocations
      WHEN OLD.cancelled_at IS NULL AND NEW.cancelled_at IS NOT NULL AND EXISTS(
        SELECT 1 FROM bulk_allocation_issues WHERE allocation_id=OLD.id AND cancelled_at IS NULL)
      BEGIN SELECT RAISE(ABORT,'先にこの引当の出庫を取り消してください。'); END""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS bulk_issue_allocation_delete BEFORE DELETE ON bulk_allocations
      WHEN EXISTS(SELECT 1 FROM bulk_allocation_issues WHERE allocation_id=OLD.id)
      BEGIN SELECT RAISE(ABORT,'出庫履歴のある引当は削除できません。'); END""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS bulk_issue_cancel_completed BEFORE UPDATE OF cancelled_at ON bulk_allocation_issues
      WHEN OLD.cancelled_at IS NULL AND NEW.cancelled_at IS NOT NULL AND EXISTS(
        SELECT 1 FROM bulk_allocations a JOIN parts p ON p.id=a.part_id JOIN production_orders o ON o.id=p.production_order_id
        WHERE a.id=OLD.allocation_id AND o.state='完了')
      BEGIN SELECT RAISE(ABORT,'先に対象の組立完了を巻き戻してください。'); END""")
    conn.commit()


def issue_index(conn):
    return {r[0]:r[1] for r in conn.execute("""SELECT a.part_id,SUM(i.quantity)
        FROM bulk_allocation_issues i JOIN bulk_allocations a ON a.id=i.allocation_id
        WHERE i.cancelled_at IS NULL AND a.cancelled_at IS NULL GROUP BY a.part_id""")}


def issue_snapshot(conn, allocation_id):
    row=conn.execute("""SELECT a.id,a.bulk_order_id,a.work_order_id,a.part_id,a.quantity,a.cancelled_at,
        COALESCE(SUM(CASE WHEN i.cancelled_at IS NULL THEN i.quantity ELSE 0 END),0)
        FROM bulk_allocations a LEFT JOIN bulk_allocation_issues i ON i.allocation_id=a.id
        WHERE a.id=? GROUP BY a.id""",(allocation_id,)).fetchone()
    if row is None: raise AllocationError('引当が見つかりません。')
    return tuple(row)


def register_issue(conn, allocation_id, issued_on, quantity, *, expected):
    try:
        if not isinstance(issued_on,str) or date.fromisoformat(issued_on).isoformat()!=issued_on: raise ValueError()
    except (TypeError,ValueError):
        raise AllocationError('出庫日はYYYY-MM-DD形式で指定してください。') from None
    if type(quantity) is not int or quantity<=0: raise AllocationError('出庫数量は1以上の整数です。')
    if conn.in_transaction: raise AllocationError('別の更新処理が進行中です。')
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        current=issue_snapshot(conn,allocation_id)
        if current!=expected: raise AllocationError('引当・出庫の状況が変更されました。再確認してください。')
        if current[5] is not None: raise AllocationError('取消済み引当には出庫できません。')
        if quantity>current[4]-current[6]: raise AllocationError('引当済み・未出庫の数量を超えています。')
        return conn.execute('INSERT INTO bulk_allocation_issues(allocation_id,issued_on,quantity,created_at) VALUES(?,?,?,?)',
             (allocation_id,issued_on,quantity,datetime.now().isoformat(timespec='seconds'))).lastrowid


def cancel_issue(conn, issue_id, *, expected, reason, mode):
    if not getattr(mode,'enabled',False): raise AllocationError('出庫の取消には管理者モードが必要です。')
    if not isinstance(reason,str) or not reason.strip(): raise AllocationError('取消理由を入力してください。')
    if conn.in_transaction: raise AllocationError('別の更新処理が進行中です。')
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        row=conn.execute('SELECT allocation_id,issued_on,quantity,created_at FROM bulk_allocation_issues WHERE id=? AND cancelled_at IS NULL',(issue_id,)).fetchone()
        if row is None or tuple(row)!=tuple(expected): raise AllocationError('出庫実績が変更されています。再確認してください。')
        conn.execute('UPDATE bulk_allocation_issues SET cancelled_at=?,cancel_reason=? WHERE id=?',
                     (datetime.now().isoformat(timespec='seconds'),reason.strip(),issue_id))
