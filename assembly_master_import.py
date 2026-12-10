"""Header-based assembly master registration; CSV and Excel clipboard share validation."""
from __future__ import annotations
import csv
import io
from pathlib import Path
from assembly_master_store import save_assembly_master

HEADERS = ('機種', '標準工程順', '工程名', '標準組立LT（日）', '集結→出庫（日）', '出庫LT（日）', '出庫→組立（日）', '備考')
KEYS = ('series', 'process_order', 'process_name', 'lead_time_days', 'collection_gap_days', 'issue_lead_days', 'assembly_gap_days', 'notes')


def read_csv_text(path):
    raw = Path(path).read_bytes()
    for encoding in ('utf-8-sig', 'cp932'):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            pass
    raise ValueError('CSVの文字コードを確認してください（UTF-8 / CP932）。')


def read_import_file(path):
    """Read CSV or XLSX using the same header and new-record validation."""
    suffix = Path(path).suffix.lower()
    if suffix == '.csv':
        return parse_rows(read_csv_text(path), ',')
    if suffix != '.xlsx':
        raise ValueError('CSVまたはXLSXファイルを指定してください。')
    from openpyxl import load_workbook
    book = load_workbook(path, read_only=True, data_only=False)
    try:
        sheet = book['組立工程マスタ'] if '組立工程マスタ' in book.sheetnames else book.active
        buffer = io.StringIO(newline='')
        writer = csv.writer(buffer)
        width = None
        for cells in sheet.iter_rows():
            values = [cell.value for cell in cells]
            if width is None:
                while values and values[-1] is None:
                    values.pop()
                width = len(values)
            elif any(v is not None for v in values[width:]):
                raise ValueError('見出しのない列にデータがあります。')
            if any(cell.data_type in ('f', 'e') for cell in cells):
                raise ValueError('数式・エラーセルは値に変換してから取り込んでください。')
            writer.writerow([int(v) if isinstance(v, float) and v.is_integer() else v for v in values[:width]])
        return parse_rows(buffer.getvalue(), ',')
    finally:
        book.close()


def parse_rows(text, delimiter):
    reader = csv.reader(io.StringIO(text.lstrip('\ufeff'), newline=''), delimiter=delimiter, strict=True)
    header = next(reader, None)
    if not header:
        raise ValueError('見出し行がありません。')
    header = [h.strip() for h in header]
    if len(set(header)) != len(header):
        raise ValueError('見出しが重複しています。')
    missing = [h for h in HEADERS[:4] if h not in header]
    unknown = set(header) - set(HEADERS) - {'工程ID'}
    if missing or unknown:
        raise ValueError(f'見出しを確認してください。不足：{", ".join(missing)}／未対応：{", ".join(sorted(unknown))}')
    result = []
    for cells in reader:
        line = reader.line_num
        if not any(c.strip() for c in cells):
            continue
        if len(cells) != len(header):
            raise ValueError(f'{line}行目：列数が見出しと異なります。')
        row = dict(zip(header, cells))
        if row.get('工程ID', '').strip():
            raise ValueError(f'{line}行目：新規登録専用です。工程ID欄を空にしてください。')
        data = {k: row.get(h, '').strip() for h, k in zip(HEADERS, KEYS)}
        if not data['series'] or not data['process_name']:
            raise ValueError(f'{line}行目：機種と工程名は必須です。')
        for k, limit in [('process_order', 99990), ('lead_time_days', 3650), *[(k, 3650) for k in KEYS[4:7]]]:
            value = data[k]
            if k in KEYS[4:7] and value in ('', '未設定'):
                data[k] = None
                continue
            if not value.isdecimal() or not 0 <= int(value) <= limit:
                raise ValueError(f'{line}行目：{HEADERS[KEYS.index(k)]}は0～{limit}の整数を指定してください。')
            data[k] = int(value)
        result.append(data)
    if not result:
        raise ValueError('登録対象がありません。')
    return result


def register_rows(conn, rows):
    """New records only. Keep the existing auto-ID allocator; rollback the whole batch."""
    if not rows:
        raise ValueError('登録対象がありません。')
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        seen = {tuple(r) for r in conn.execute('SELECT series, process_order, process_name FROM assembly_process_masters')}
        ids = []
        for row in rows:
            key = tuple(row[k] for k in ('series', 'process_order', 'process_name'))
            if key in seen:
                raise ValueError(f'同じ機種・工程順・工程名が存在します：{key[0]} / {key[1]} / {key[2]}')
            seen.add(key)
            ids.append(save_assembly_master(conn, **row, _manage_transaction=False))
        return ids
