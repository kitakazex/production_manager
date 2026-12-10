"""Explicit internal/external vendor classification; never infer from a name."""

def ensure_vendor_classification(conn):
    if 'owner_kind' not in {r[1] for r in conn.execute('PRAGMA table_info(vendor_masters)')}:
        conn.execute("ALTER TABLE vendor_masters ADD COLUMN owner_kind TEXT NOT NULL DEFAULT '' CHECK(owner_kind IN ('','社内','社外'))")


def validate_owner_kind(value):
    if value not in ('', '社内', '社外'):
        raise ValueError('担当区分は未設定・社内・社外から選択してください。')
    return value


def resolve_vendor_name(conn, value):
    """Exact master name first; accept only an exact legacy code/name pair."""
    value = (value or '').strip()
    if not value:
        return None
    row = conn.execute('SELECT vendor_name FROM vendor_masters WHERE vendor_name=? COLLATE NOCASE', (value,)).fetchone()
    if row:
        return row[0]
    rows = conn.execute("SELECT vendor_name FROM vendor_masters WHERE (vendor_code || ' ' || vendor_name)=? COLLATE NOCASE", (value,)).fetchall()
    return rows[0][0] if len(rows) == 1 else None
