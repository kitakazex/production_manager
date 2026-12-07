"""MES製作指示の最小管理単位。製番・MRP・手配テーブルとは独立。"""
from datetime import date, datetime


class WorkOrderError(ValueError):
    pass


def create_work_order_tables(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS mes_work_orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        work_order_no TEXT NOT NULL UNIQUE,
        part_no TEXT NOT NULL,
        planned_quantity INTEGER NOT NULL CHECK(planned_quantity > 0),
        required_date TEXT,
        route_code TEXT NOT NULL DEFAULT '',
        notes TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL
    )''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_mes_work_orders_part ON mes_work_orders(part_no)')
    conn.commit()


def register_work_order(conn, work_order_no, part_no, quantity, required_date='', route_code='', notes=''):
    """製作指示を新規作成する。既存の手配・加工実績へは書き込まない。"""
    if not isinstance(work_order_no, str) or not work_order_no.strip():
        raise WorkOrderError('製作指示番号を入力してください')
    if not isinstance(part_no, str) or not part_no.strip():
        raise WorkOrderError('品番を入力してください')
    if type(quantity) is not int or quantity <= 0:
        raise WorkOrderError('指示数量は1以上の整数で入力してください')
    if not isinstance(required_date, str):
        raise WorkOrderError('必要日の形式が不正です')
    required_date = required_date.strip()
    if required_date:
        try:
            if date.fromisoformat(required_date).isoformat() != required_date:
                raise ValueError
        except ValueError:
            raise WorkOrderError('必要日はYYYY-MM-DD形式で入力してください') from None
    if not isinstance(route_code, str) or not isinstance(notes, str):
        raise WorkOrderError('工程ルートIDまたは備考が不正です')
    try:
        with conn:
            cursor = conn.execute('''INSERT INTO mes_work_orders
                (work_order_no, part_no, planned_quantity, required_date, route_code, notes, created_at)
                VALUES (?,?,?,?,?,?,?)''',
                (work_order_no.strip(), part_no.strip(), quantity, required_date or None,
                 route_code.strip(), notes.strip(), datetime.now().isoformat(timespec='seconds')))
            return cursor.lastrowid
    except __import__('sqlite3').IntegrityError as exc:
        if 'UNIQUE constraint failed: mes_work_orders.work_order_no' in str(exc):
            raise WorkOrderError('同じ製作指示番号が既に登録されています') from None
        raise


def list_work_orders(conn):
    return conn.execute('''SELECT id, work_order_no, part_no, planned_quantity,
                                  required_date, route_code, notes, created_at
                           FROM mes_work_orders ORDER BY id DESC''').fetchall()
