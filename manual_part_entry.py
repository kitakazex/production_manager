"""Insert new demand lines only; never overwrite existing demand or supply."""
from datetime import datetime
import csv
import re
import sqlite3
from item_master import fill_item_fields

FIELDS = ('part_no', 'part_name', 'quantity', 'drawing_no', 'material', 'notes')

class PartEntryError(ValueError):
    pass


def preview_parts(conn, order_id, rows):
    """Return valid (row number, normalized values) and row-level errors."""
    if not conn.execute('SELECT 1 FROM production_orders WHERE id=?', (order_id,)).fetchone():
        raise PartEntryError('対象の生産計画が存在しません。')
    existing = {r[0] for r in conn.execute('SELECT part_no FROM parts WHERE production_order_id=?', (order_id,))}
    valid, errors, seen = [], [], set()
    for i, row in enumerate(rows, 1):
        values = [str(row.get(k) if row.get(k) is not None else '').strip() for k in FIELDS]
        if not any(values):
            continue
        no, name, qty, drawing, material, notes = values
        if not no:
            errors.append((i, '品番が空です。')); continue
        if not re.fullmatch(r'[0-9]+', qty) or len(qty.lstrip('0')) > 19 or not 0 < int(qty.lstrip('0') or '0') <= 9223372036854775807:
            errors.append((i, '個数は正の整数を指定してください。')); continue
        if no in existing:
            errors.append((i, '同じ組立工程に登録済みです。既存明細は変更しません。追加・補充数量の専用登録は後続対応です。')); continue
        if no in seen:
            errors.append((i, '入力表内で品番が重複しています。')); continue
        seen.add(no)
        name, material = fill_item_fields(conn, no, name, material)
        valid.append((i, (no, name, int(qty.lstrip('0')), drawing, material, notes)))
    return valid, errors


def insert_parts(conn, order_id, rows, expected):
    """Insert only the reviewed valid rows, atomically; recheck under write lock."""
    if not expected:
        raise PartEntryError('登録可能な明細がありません。')
    if conn.in_transaction:
        raise PartEntryError('別の更新処理が進行中です。')
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        valid, _ = preview_parts(conn, order_id, rows)
        if valid != expected:
            raise PartEntryError('確認後に登録条件が変わりました。再確認してください。')
        now = datetime.now().isoformat(timespec='seconds')
        ids = []
        for _, values in valid:
            cur = conn.execute('''INSERT INTO parts
                (production_order_id,part_no,part_name,quantity,drawing_no,material,notes,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?)''', (order_id, *values, now, now))
            ids.append(cur.lastrowid)
        return ids


def preview_file_parts(conn, rows):
    """Resolve each file row to an existing order; never create or move orders."""
    groups, errors = {}, []
    for i, row in enumerate(rows, 1):
        prod, assembly = (str(row.get(k) if row.get(k) is not None else '').strip()
                          for k in ('production_no', 'assembly_process'))
        if not prod or not assembly:
            errors.append((i, '製番・組立工程IDが必要です。')); continue
        match = conn.execute('SELECT id FROM production_orders WHERE production_no=? AND assembly_process=?', (prod, assembly)).fetchone()
        if not match:
            choices = [str(r[0]) for r in conn.execute('SELECT assembly_process FROM production_orders WHERE production_no=? ORDER BY assembly_process', (prod,))]
            errors.append((i, f'製番={prod}／組立工程ID={assembly} が存在しません（完全一致）。登録済みID：{"、".join(choices) if choices else "該当製番なし"}')); continue
        groups.setdefault((match[0], prod, assembly), []).append((i, row))
    valid = []
    for (oid, prod, assembly), group in groups.items():
        good, bad = preview_parts(conn, oid, [row for _, row in group])
        valid.extend((group[n-1][0], oid, prod, assembly, values) for n, values in good)
        errors.extend((group[n-1][0], msg) for n, msg in bad)
    return sorted(valid), sorted(errors)


def insert_file_parts(conn, rows, expected):
    if not expected:
        raise PartEntryError('登録可能な明細がありません。')
    if conn.in_transaction:
        raise PartEntryError('別の更新処理が進行中です。')
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        valid, _ = preview_file_parts(conn, rows)
        if valid != expected:
            raise PartEntryError('確認後に登録条件が変わりました。再確認してください。')
        now = datetime.now().isoformat(timespec='seconds')
        ids = []
        for _, oid, _, _, values in valid:
            cur = conn.execute('''INSERT INTO parts
                (production_order_id,part_no,part_name,quantity,drawing_no,material,notes,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?)''', (oid, *values, now, now))
            ids.append(cur.lastrowid)
        return ids


def write_part_template(conn, path, target=None):
    """Export exact import identifiers without changing the database."""
    if target == 'all':
        rows = conn.execute('SELECT production_no, assembly_process FROM production_orders ORDER BY production_no, assembly_process').fetchall()
    elif target is None:
        rows = []
    else:
        rows = conn.execute('SELECT production_no, assembly_process FROM production_orders WHERE id=?', (target,)).fetchall()
        if not rows:
            raise PartEntryError('対象の生産計画が存在しません。')
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['製番','組立工程ID','品番','品名','数量','図番','材質','備考'])
        for prod, assembly in rows:
            writer.writerow([prod, assembly, '', '', '', '', '', ''])
