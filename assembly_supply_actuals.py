"""Explicit Sub Assy logistics reports, independent of part quantities."""
from datetime import datetime
from assembly_master_store import format_assembly_master_id
from progress_logistics import STAGES, PERCENT

STATES = ('納入前', *STAGES)


def ensure_assembly_supply_actuals(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS assembly_supply_actuals (
        source_order_id INTEGER PRIMARY KEY REFERENCES production_orders(id) ON DELETE RESTRICT,
        target_order_id INTEGER NOT NULL REFERENCES production_orders(id) ON DELETE RESTRICT,
        stage TEXT NOT NULL CHECK(stage IN ('納入前','納入済','検査済','入庫済','出庫準備','出庫済')),
        updated_at TEXT NOT NULL,
        CHECK(source_order_id != target_order_id))""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS protect_assembly_supply_state
        BEFORE UPDATE OF state ON production_orders
        WHEN NEW.state != '完了' AND EXISTS(SELECT 1 FROM assembly_supply_actuals
            WHERE source_order_id=OLD.id AND stage != '納入前')
        BEGIN SELECT RAISE(ABORT,'先にSub Assy物流状態を納入前へ戻してください。'); END""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS protect_assembly_supply_identity
        BEFORE UPDATE OF series,production_no,assembly_process ON production_orders
        WHEN (NEW.series != OLD.series OR NEW.production_no != OLD.production_no OR NEW.assembly_process != OLD.assembly_process)
          AND EXISTS(SELECT 1 FROM assembly_supply_actuals WHERE source_order_id=OLD.id OR target_order_id=OLD.id)
        BEGIN SELECT RAISE(ABORT,'Sub Assy供給実績の関連工程は変更できません。'); END""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS protect_assembly_supply_delete
        BEFORE DELETE ON production_orders
        WHEN EXISTS(SELECT 1 FROM assembly_supply_actuals WHERE source_order_id=OLD.id OR target_order_id=OLD.id)
        BEGIN SELECT RAISE(ABORT,'Sub Assy供給実績の関連工程は削除できません。'); END""")
    conn.commit()


def supply_records(conn):
    return {r[0]: (r[1], r[2]) for r in conn.execute(
        'SELECT source_order_id,target_order_id,stage FROM assembly_supply_actuals')}


def resolve_supply_target(conn, source_id):
    source = conn.execute('SELECT series,production_no,assembly_process FROM production_orders WHERE id=?',(source_id,)).fetchone()
    if source is None:
        raise ValueError('生産計画が見つかりません。')
    masters = {r[0]: r for r in conn.execute('SELECT id,assembly_kind,supply_to_master_id FROM assembly_process_masters WHERE series=?',(source[0],))}
    plans = conn.execute("""SELECT p.id,p.assembly_process,l.master_id FROM production_orders p
        LEFT JOIN assembly_plan_master_links l ON l.production_order_id=p.id
        WHERE p.series=? AND p.production_no=?""",(source[0],source[1])).fetchall()
    by_code = {format_assembly_master_id(i): i for i in masters}
    resolved = {r[0]: r[2] if r[2] is not None else by_code.get(r[1]) for r in plans}
    mid = resolved.get(source_id)
    master = masters.get(mid)
    if master is None or master[1] != 'Sub Assy' or master[2] is None:
        raise ValueError('組立工程マスタでSub Assyと供給先Assyを設定してください。')
    if list(resolved.values()).count(mid) != 1:
        raise ValueError('供給元工程を一意に特定できません。')
    target = masters.get(master[2])
    candidates = [oid for oid, m in resolved.items() if m == master[2]]
    if target is None or target[1] != 'Assy' or len(candidates) != 1:
        raise ValueError('同じ製番の供給先Assy工程を一意に特定できません。組立工程を確認してください。')
    return candidates[0]


def update_supply_stage(conn, source_id, expected, stage, *, mode=None, expected_target=None):
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        return write_supply_stage(conn, source_id, expected, stage, mode=mode, expected_target=expected_target)


def write_supply_stage(conn, source_id, expected, stage, *, mode=None, expected_target=None):
    if not conn.in_transaction:
        raise ValueError('更新トランザクションが必要です。')
    if stage not in STATES or expected not in STATES:
        raise ValueError('未定義の物流状態です。')
    row = conn.execute('SELECT state FROM production_orders WHERE id=?',(source_id,)).fetchone()
    if row is None:
        raise ValueError('生産計画が見つかりません。')
    saved = conn.execute('SELECT target_order_id,stage FROM assembly_supply_actuals WHERE source_order_id=?',(source_id,)).fetchone()
    old = saved[1] if saved else '納入前'
    if old != expected:
        raise ValueError('物流状態が変更されています。一覧を再確認してください。')
    if stage == old:
        return False
    if STATES.index(stage) < STATES.index(old):
        if not getattr(mode,'enabled',False):
            raise ValueError('物流状態の巻き戻しには管理者モードが必要です。')
        if saved and old=='出庫済' and conn.execute("SELECT 1 FROM production_orders WHERE id=? AND state='完了'",(saved[0],)).fetchone():
            raise ValueError('先に供給先Assyの完了を巻き戻してください。')
    if stage != '納入前' and row[0] != '完了':
        raise ValueError('Sub Assyの組立工程を完了してから物流状態を変更してください。')
    target = saved[0] if saved else resolve_supply_target(conn,source_id)
    if expected_target is not None and target != expected_target:
        raise ValueError('供給先が変更されています。一覧を再確認してください。')
    conn.execute("""INSERT INTO assembly_supply_actuals(source_order_id,target_order_id,stage,updated_at)
        VALUES(?,?,?,?) ON CONFLICT(source_order_id) DO UPDATE SET stage=excluded.stage,updated_at=excluded.updated_at""",
        (source_id,target,stage,datetime.now().isoformat(timespec='seconds')))
    return True
