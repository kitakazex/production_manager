"""Explicit procurement removal; never remove linked manufacturing facts."""
from procurement_conflicts import ProcurementConflict

TABLES = (
    ('bulk_procurement_additions', 'まとめ追加手配'),
    ('bulk_procurement_demands', 'まとめ手配要求関連'),
    ('bulk_procurement_edits', 'まとめ手配構成変更履歴'),
    ('bulk_procurement_cancellations', 'まとめ手配取消履歴'),
    ('bulk_procurement_orders', 'まとめ手配'),
    ('procurements', '個別手配工程（通常・追加）'),
)

def exists(conn, table):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None

def cleanup_counts(conn):
    return {label: conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0] for table,label in TABLES if exists(conn,table)}

def clear_all_procurement(conn):
    from work_order_issue import guard_archive_scope
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        guard_archive_scope(conn, 'procurements')
        count = sum(cleanup_counts(conn).values())
        for table, _ in TABLES:
            if exists(conn, table):
                conn.execute(f'DELETE FROM {table}')
        if conn.execute('PRAGMA foreign_key_check').fetchone():
            raise ProcurementConflict('関連データの整合性を維持できないためクリアを中止しました。')
    return count

def guard_step_removal(conn, row):
    if exists(conn, 'mes_work_order_sources') and conn.execute('SELECT 1 FROM mes_work_order_sources WHERE part_id=? AND route_id=?', (row['part_id'], row['route_id'])).fetchone():
        raise ProcurementConflict('製作指示に接続済みの手配経路は工程削除できません。')
    if row['is_additional'] and conn.execute('SELECT COUNT(*) FROM procurements WHERE part_id=? AND route_id=? AND is_additional=1', (row['part_id'],row['route_id'])).fetchone()[0] <= 1:
        raise ProcurementConflict('追加手配の最後の工程は削除できません。追加手配全体の取消は後続対応です。')


def additional_removal_preview(conn, procurement_id, *, whole_route=True):
    """Capture the exact route identity and all rows affected by deletion."""
    conn_row = conn.execute('SELECT * FROM procurements WHERE id=?', (procurement_id,))
    row = conn_row.fetchone()
    old = dict(zip((d[0] for d in conn_row.description), row)) if row is not None else None
    if not old or old['is_additional'] != 1 or old['route_id'] <= 0:
        raise ProcurementConflict('対象の個別追加手配が存在しません。')
    cur = conn.execute('SELECT * FROM procurements WHERE part_id=? AND route_id=? AND is_additional=1 ORDER BY id', (old['part_id'], old['route_id']))
    rows = [dict(zip((d[0] for d in cur.description), r)) for r in cur]
    if exists(conn, 'mes_work_order_sources') and conn.execute('SELECT 1 FROM mes_work_order_sources WHERE part_id=? AND route_id=?', (old['part_id'], old['route_id'])).fetchone():
        raise ProcurementConflict('製作指示に接続済みです。管理者モードで関連する製作指示を先に削除してください。')
    if exists(conn, 'mes_work_order_operation_sources') and any(conn.execute('SELECT 1 FROM mes_work_order_operation_sources WHERE procurement_id=?', (r['id'],)).fetchone() for r in rows):
        raise ProcurementConflict('製作指示工程に接続済みです。関連する製作指示を先に削除してください。')
    return {'selected_id': procurement_id, 'whole_route': whole_route or len(rows)==1, 'rows': rows}


def admin_remove_additional(conn, expected, *, mode, confirmed=False):
    if not mode.enabled or confirmed is not True:
        raise ProcurementConflict('管理者モードと明示確認が必要です。')
    if conn.in_transaction:
        raise ProcurementConflict('別の更新処理が進行中です。')
    conn.execute('BEGIN IMMEDIATE')
    try:
        current = additional_removal_preview(conn, expected['selected_id'], whole_route=expected['whole_route'])
        if current != expected:
            raise ProcurementConflict('追加手配が変更されました。再確認してください。')
        rows = current['rows']
        targets = rows if current['whole_route'] else [r for r in rows if r['id']==current['selected_id']]
        for r in targets:
            conn.execute('DELETE FROM procurements WHERE id=? AND part_id=? AND route_id=? AND is_additional=1', (r['id'], r['part_id'], r['route_id']))
        if conn.execute('PRAGMA foreign_key_check').fetchone():
            raise ProcurementConflict('関連データの整合性を維持できないため削除を中止しました。')
        conn.commit()
        return len(targets)
    except BaseException:
        conn.rollback()
        raise
