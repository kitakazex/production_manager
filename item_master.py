"""Independent item definitions; never rewrite existing production facts."""
import csv
import io
from pathlib import Path
from datetime import datetime

HEADERS = ('品番', '品名', '材質')
REFERENCE_TABLES = ('parts', 'route_masters', 'mes_work_orders', 'bulk_procurement_orders')


def has_table(conn, name):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def ensure_item_master(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS item_masters(
        part_no TEXT PRIMARY KEY NOT NULL CHECK(length(trim(part_no))>0),
        part_name TEXT NOT NULL CHECK(length(trim(part_name))>0),
        material TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    conn.commit()


def get_item(conn, part_no):
    if not has_table(conn, 'item_masters'):
        return None
    return conn.execute('SELECT part_no,part_name,material FROM item_masters WHERE part_no=?',(part_no,)).fetchone()


def list_items(conn):
    return conn.execute('SELECT part_no,part_name,material FROM item_masters ORDER BY part_no COLLATE NOCASE,part_no').fetchall()


def clean_values(part_no, part_name, material=''):
    vals = tuple(str(v if v is not None else '').strip() for v in (part_no,part_name,material))
    if not vals[0] or not vals[1]:
        raise ValueError('品番と品名は必須です。')
    return vals


def save_item(conn, part_no, part_name, material='', *, edit=False):
    values = clean_values(part_no,part_name,material)
    now = datetime.now().isoformat(timespec='seconds')
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        if edit:
            if not conn.execute('UPDATE item_masters SET part_name=?,material=?,updated_at=? WHERE part_no=?',
                                (values[1],values[2],now,values[0])).rowcount:
                raise ValueError('品目が見つかりません。')
        else:
            conn.execute('INSERT INTO item_masters VALUES(?,?,?,?,?)',(*values,now,now))


def register_items(conn, rows, *, skipped=None):
    """Register new items, preserving existing items and earlier duplicate rows."""
    vals = [clean_values(*r) for r in rows]
    if not vals:
        raise ValueError('登録対象がありません。')
    now = datetime.now().isoformat(timespec='seconds')
    count = 0
    ignored = []
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        for row in vals:
            if get_item(conn,row[0]) is not None:
                ignored.append(row[0])
                continue
            conn.execute('INSERT INTO item_masters VALUES(?,?,?,?,?)',(*row,now,now))
            count += 1
    if skipped is not None:
        skipped.extend(ignored)
    return count


def delete_item(conn, part_no):
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        for table in REFERENCE_TABLES:
            if has_table(conn, table) and conn.execute(f'SELECT 1 FROM {table} WHERE part_no=? LIMIT 1',(part_no,)).fetchone():
                raise ValueError('部品表・加工工程・製作指示・まとめ手配で使用中の品目は削除できません。')
        conn.execute('DELETE FROM item_masters WHERE part_no=?',(part_no,))


def candidate_items(conn):
    """Observe unregistered existing numbers, mark inconsistent names/materials."""
    entries = {}
    registered = {r[0] for r in list_items(conn)}
    for table in REFERENCE_TABLES:
        if has_table(conn, table):
            for (no,) in conn.execute(f'SELECT DISTINCT part_no FROM {table}'):
                if no and no.strip() and no not in registered:
                    entries.setdefault(no, (set(),set()))
    if has_table(conn,'parts'):
        for no,name,mat in conn.execute('SELECT DISTINCT part_no,part_name,material FROM parts'):
            if no in entries:
                for val, bucket in zip((name,mat),entries[no]):
                    if val and val.strip():
                        bucket.add(val.strip())
    result = []
    for no,(names,mats) in sorted(entries.items()):
        problem = '品名・材質に複数候補' if len(names)>1 or len(mats)>1 else ('品名未登録' if not names else '')
        result.append((no,' / '.join(sorted(names)),' / '.join(sorted(mats)),problem))
    return result


def register_candidates(conn, rows):
    """Recheck candidate identities against changes before accepting a selection."""
    values = [clean_values(*row) for row in rows]
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        available = {(no,name,mat) for no,name,mat,error in candidate_items(conn) if not error}
        if not values or not set(values)<=available or len(set(values))!=len(values):
            raise ValueError('候補が変更されました。再表示して確認してください。')
        now = datetime.now().isoformat(timespec='seconds')
        conn.executemany('INSERT INTO item_masters VALUES(?,?,?,?,?)',[(*r,now,now) for r in values])
    return len(values)


def fill_item_fields(conn, part_no, name, material):
    """Fill only omitted fields for a new demand; explicit source values win."""
    item = get_item(conn, part_no)
    return (name or item[1],material or item[2]) if item else (name,material)


def parse_item_rows(text, delimiter=','):
    reader = csv.reader(io.StringIO(text.lstrip('\ufeff')), delimiter=delimiter, strict=True)
    headers = next(reader,None)
    if not headers:
        raise ValueError('見出し行を含めてください。')
    headers = ['材質' if h.strip()=='材料' else h.strip() for h in headers]
    if len(set(headers))!=len(headers) or not {'品番','品名'}<=set(headers) or not set(headers)<=set(HEADERS):
        raise ValueError('見出しは品番・品名・材質（材料）です。')
    result=[]
    for i, row in enumerate(reader,2):
        if not any(v.strip() for v in row):
            continue
        if len(row)!=len(headers):
            raise ValueError(f'{i}行目：列数が一致しません。')
        values=dict(zip(headers,row))
        result.append(clean_values(values['品番'],values['品名'],values.get('材質','')))
    if not result:
        raise ValueError('登録対象がありません。')
    return result


def read_item_file(path):
    path=Path(path)
    if path.suffix.lower()=='.csv':
        raw=path.read_bytes()
        for enc in ('utf-8-sig','cp932'):
            try: text=raw.decode(enc)
            except UnicodeDecodeError: continue
            return parse_item_rows(text)
        raise ValueError('CSVの文字コードを確認してください。')
    if path.suffix.lower()!='.xlsx':
        raise ValueError('CSVまたはXLSXを指定してください。')
    from openpyxl import load_workbook
    book=load_workbook(path,read_only=True,data_only=False)
    try:
        sheet=book['品目マスタ'] if '品目マスタ' in book.sheetnames else book.active
        buf=io.StringIO()
        writer=csv.writer(buf)
        width=None
        for cells in sheet.iter_rows():
            if any(c.data_type in ('f','e') for c in cells):
                raise ValueError('数式・エラーセルは値に変換してください。')
            vals=[c.value for c in cells]
            if width is None:
                while vals and vals[-1] is None: vals.pop()
                width=len(vals)
            if any(v is not None for v in vals[width:]):
                raise ValueError('見出しのない列に値があります。')
            writer.writerow(vals[:width])
        return parse_item_rows(buf.getvalue())
    finally:
        book.close()
