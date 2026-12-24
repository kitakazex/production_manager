"""Explicit processing-name registration; never rewrite historical definitions."""
from datetime import datetime

def unregistered_processing_name(conn, kind, name, *, previous=None):
    """An unchanged historical name or blank value needs no registration."""
    name = (name or '').strip()
    if not name:
        return None
    if previous is not None and previous[0] == kind and (previous[1] or "").strip() == name:
        return None
    found = conn.execute("SELECT 1 FROM choice_masters WHERE category='processing_details' AND value=?", (name,)).fetchone()
    return None if found else name

def register_processing_name(conn, name):
    """Use the caller's transaction. Existing order and values remain untouched."""
    name = name.strip()
    if not name:
        raise ValueError('加工内容は必須です。')
    now = datetime.now().isoformat(timespec='seconds')
    conn.execute("""INSERT OR IGNORE INTO choice_masters
                  (category,value,sort_order,progress_percent,created_at,updated_at)
                  VALUES('processing_details',?,100,NULL,?,?)""", (name,now,now))

def route_processing_candidates(conn, rows, *, skip_existing=True):
    """Preview importable route steps, ignoring duplicates and missing item identities."""
    from item_master import get_item
    names = set()
    seen = set()
    for row in rows:
        part = str(row.get('part_no') or '').strip()
        route = str(row.get('route_name') or '標準工程').strip()
        try:
            order = int(float(row.get('process_order')))
        except (TypeError,ValueError,OverflowError):
            continue
        if not part:
            continue
        master = conn.execute('SELECT id FROM route_masters WHERE part_no=? AND route_name=?', (part,route)).fetchone()
        if master is None and not get_item(conn,part):
            continue
        old = conn.execute('SELECT procurement_type,processing_details FROM route_master_steps WHERE route_master_id=? AND process_order=?',(master[0],order)).fetchone() if master else None
        key = part,route,order
        if skip_existing and (old is not None or key in seen):
            continue
        seen.add(key)
        value = unregistered_processing_name(conn,str(row.get('procurement_type') or '加工').strip(),str(row.get('processing_details') or '').strip(),previous=old)
        if value:
            names.add(value)
    return sorted(names)


def display_processing_content(kind, name):
    """All procurement types display the stored processing content."""
    return name or ''

def procurement_stage_label(kind, name):
    return name or ('部品購入' if kind == '部品購入' else '（内容未設定）')
