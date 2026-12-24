"""機種別組立工程マスタ。MESの工程実績や既存の品番別工程とは独立。"""
from __future__ import annotations

from datetime import datetime
from contextlib import nullcontext
import sqlite3
from uuid import uuid4

_UNCHANGED = object()
_SETTINGS = ("collection_gap_days", "issue_lead_days", "assembly_gap_days")
ASSEMBLY_KINDS = ("Sub Assy", "Assy")


def format_assembly_master_id(item_id: int) -> str:
    """SQLiteの不変の内部IDを、画面・CSV用の一意な工程IDへ整形する。"""
    return f"ID-{int(item_id):03d}"


def ensure_assembly_master_tables(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS assembly_process_masters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            series TEXT NOT NULL CHECK(length(trim(series)) > 0),
            assembly_process TEXT NOT NULL CHECK(length(trim(assembly_process)) > 0),
            process_order INTEGER NOT NULL DEFAULT 10 CHECK(process_order >= 0),
            process_name TEXT NOT NULL DEFAULT '',
            lead_time_days INTEGER NOT NULL DEFAULT 0 CHECK(lead_time_days >= 0),
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(series, assembly_process)
        )
    """)
    conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_assembly_process_masters_series_order
        ON assembly_process_masters(series, process_order, id)
    """)
    # Additive migration: existing records remain NULL until explicitly registered.
    columns = {r[1] for r in conn.execute('PRAGMA table_info(assembly_process_masters)')}
    for name in ('collection_gap_days', 'issue_lead_days', 'assembly_gap_days'):
        if name not in columns:
            conn.execute(f'ALTER TABLE assembly_process_masters ADD COLUMN {name} INTEGER CHECK({name} BETWEEN 0 AND 3650)')
    if 'assembly_kind' not in columns:
        conn.execute("ALTER TABLE assembly_process_masters ADD COLUMN assembly_kind TEXT CHECK(assembly_kind IN ('Sub Assy','Assy'))")
    if 'supply_to_master_id' not in columns:
        conn.execute("ALTER TABLE assembly_process_masters ADD COLUMN supply_to_master_id INTEGER REFERENCES assembly_process_masters(id) ON DELETE RESTRICT")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_assembly_supply_target ON assembly_process_masters(supply_to_master_id)")
    conn.commit()


def list_assembly_masters(conn: sqlite3.Connection):
    return conn.execute("""
        SELECT id, series, assembly_process, process_order, process_name,
               lead_time_days, collection_gap_days, issue_lead_days, assembly_gap_days, notes,
               assembly_kind, supply_to_master_id FROM assembly_process_masters
        ORDER BY series COLLATE NOCASE, process_order, assembly_process
    """).fetchall()


def _validate_master_supply(conn, item_id, series, process_order, kind, target_id):
    """Only an explicitly classified later Assy of the same model can receive a Sub Assy."""
    if kind not in (None, *ASSEMBLY_KINDS):
        raise ValueError('組立区分は未設定、Sub Assy、Assyのいずれかです。')
    if target_id is not None:
        if kind != 'Sub Assy' or target_id == item_id:
            raise ValueError('供給先はSub Assyから別のAssyへ指定してください。')
        target = conn.execute('SELECT series,process_order,assembly_kind FROM assembly_process_masters WHERE id=?',(target_id,)).fetchone()
        if target is None or target[0] != series or target[2] != 'Assy' or target[1] <= process_order:
            raise ValueError('供給先は同じ機種の後工程にあるAssyを指定してください。')
    for source in conn.execute('SELECT series,process_order,assembly_kind FROM assembly_process_masters WHERE supply_to_master_id=?',(item_id,)):
        if kind != 'Assy' or source[0] != series or source[2] != 'Sub Assy' or source[1] >= process_order:
            raise ValueError('この工程へのSub Assy供給設定があります。先に供給元の設定を見直してください。')


def save_assembly_supply(conn, item_id, kind, target_id, *, expected=None, _manage_transaction=True):
    """Update classification and destination together; do not touch production plans."""
    with (conn if _manage_transaction else nullcontext()):
        if _manage_transaction:
            conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT series,process_order,assembly_kind,supply_to_master_id FROM assembly_process_masters WHERE id=?',(item_id,)).fetchone()
        if row is None:
            raise ValueError('組立工程マスタが見つかりません。')
        if expected is not None and tuple(row[2:]) != tuple(expected):
            raise ValueError('供給設定が変更されています。画面を開き直してください。')
        _validate_master_supply(conn,item_id,row[0],row[1],kind,target_id)
        if tuple(row[2:]) == (kind,target_id):
            return False
        conn.execute('UPDATE assembly_process_masters SET assembly_kind=?,supply_to_master_id=?,updated_at=? WHERE id=?',
                     (kind,target_id,datetime.now().isoformat(timespec='seconds'),item_id))
    return True


def save_assembly_master(conn: sqlite3.Connection, *, series: str,
                         process_order: int,
                         process_name: str, lead_time_days: int,
                         notes: str = '', item_id: int | None = None,
                         assembly_process: str | None = None,
                         collection_gap_days=_UNCHANGED, issue_lead_days=_UNCHANGED,
                         assembly_gap_days=_UNCHANGED, _manage_transaction=True) -> int:
    series = series.strip()
    process_name = process_name.strip()
    if not series or not process_name:
        raise ValueError('機種と工程名は必須です。')
    if assembly_process is not None:
        assembly_process = assembly_process.strip()
        if not assembly_process:
            raise ValueError('組立工程の旧識別子は空にできません。')
    if process_order < 0 or lead_time_days < 0:
        raise ValueError('工程順と標準LTは0以上を指定してください。')
    settings = {k: v for k, v in zip(_SETTINGS, (collection_gap_days, issue_lead_days, assembly_gap_days)) if v is not _UNCHANGED}
    for value in settings.values():
        if value is not None and (type(value) is not int or not 0 <= value <= 3650):
            raise ValueError('日程設定は未設定または0～3650日の整数を指定してください。')
    def save_settings(target_id):
        if settings:
            assignments = ', '.join(f'{k}=?' for k in settings)
            conn.execute(f'UPDATE assembly_process_masters SET {assignments} WHERE id=?',
                         (*settings.values(), target_id))
    now = datetime.now().isoformat(timespec='seconds')
    with (conn if _manage_transaction else nullcontext()):
        if _manage_transaction and not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        if item_id is None:
            # 既存DBの旧列は残す。新規登録は一時識別子を使い、採番後にID表記へ統一する。
            stored_process = assembly_process or f'__auto__{uuid4().hex}'
            cur = conn.execute("""
                INSERT INTO assembly_process_masters
                (series, assembly_process, process_order, process_name, lead_time_days,
                 notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (series, stored_process, process_order, process_name,
                  lead_time_days, notes.strip(), now, now))
            new_id = int(cur.lastrowid)
            if assembly_process is None:
                conn.execute('UPDATE assembly_process_masters SET assembly_process=? WHERE id=?',
                             (format_assembly_master_id(new_id), new_id))
            save_settings(new_id)
            return new_id
        # 供給関係を既存マスタ編集で壊さない。
        original = conn.execute('SELECT assembly_kind,supply_to_master_id FROM assembly_process_masters WHERE id=?', (item_id,)).fetchone()
        if original is None:
            raise ValueError('対象の組立工程マスタが見つかりません。')
        _validate_master_supply(conn,item_id,series,process_order,original[0],original[1])
        # 旧組立工程列は既存データとの互換のため保持し、通常の編集では変更しない。
        if assembly_process is None:
            row = conn.execute('SELECT assembly_process FROM assembly_process_masters WHERE id=?',
                               (item_id,)).fetchone()
            if row is None:
                raise ValueError('対象の組立工程マスタが見つかりません。')
            assembly_process = row[0]
        cur = conn.execute("""
            UPDATE assembly_process_masters SET
                series=?, assembly_process=?, process_order=?, process_name=?,
                lead_time_days=?, notes=?, updated_at=? WHERE id=?
        """, (series, assembly_process, process_order, process_name.strip(),
              lead_time_days, notes.strip(), now, item_id))
        if cur.rowcount != 1:
            raise ValueError('対象の組立工程マスタが見つかりません。')
        save_settings(item_id)
        return item_id


def delete_assembly_master(conn: sqlite3.Connection, item_id: int) -> None:
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        if conn.execute('SELECT 1 FROM assembly_process_masters WHERE supply_to_master_id=?', (item_id,)).fetchone():
            raise ValueError('Sub Assyの供給先として登録されています。先に供給設定を見直してください。')
        conn.execute('DELETE FROM assembly_process_masters WHERE id=?', (item_id,))


def save_schedule_batch(conn, series, original, settings):
    """Update only preparation settings, atomically, for one model."""
    if set(original) != set(settings) or not settings:
        raise ValueError('対象工程が一致しません。')
    for values in settings.values():
        if len(values) != 3 or any(v is not None and (type(v) is not int or not 0 <= v <= 3650) for v in values):
            raise ValueError('日程設定は未設定または0～3650日の整数を指定してください。')
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        current = {r[0]: tuple(r[1:]) for r in conn.execute(
            'SELECT id, collection_gap_days, issue_lead_days, assembly_gap_days FROM assembly_process_masters WHERE series=?', (series,))}
        if current != original:
            raise ValueError('マスタが変更されました。画面を開き直してください。')
        now = datetime.now().isoformat(timespec='seconds')
        for mid, values in settings.items():
            if tuple(values) != original[mid]:
                conn.execute('UPDATE assembly_process_masters SET collection_gap_days=?, issue_lead_days=?, assembly_gap_days=?, updated_at=? WHERE id=? AND series=?', (*values, now, mid, series))
