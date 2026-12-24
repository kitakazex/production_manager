"""Header-based assembly master registration; CSV and Excel clipboard share validation."""
from __future__ import annotations
import csv
import io
import re
import unicodedata
from pathlib import Path
from assembly_master_store import save_assembly_master, save_assembly_supply, format_assembly_master_id, ASSEMBLY_KINDS

# Order follows the master table and shared Excel output; parsing is header-based.
HEADERS = ('機種', '標準工程順', '工程名', '組立区分', '供給先Assy', '標準組立LT（日）', '集結→出庫（日）', '出庫LT（日）', '出庫→組立（日）', '備考')
KEYS = ('series', 'process_order', 'process_name', 'assembly_kind', 'supply_to', 'lead_time_days', 'collection_gap_days', 'issue_lead_days', 'assembly_gap_days', 'notes')
REQUIRED_HEADERS = ('機種','標準工程順','工程名','標準組立LT（日）')
SCHEDULE_KEYS = ('collection_gap_days','issue_lead_days','assembly_gap_days')
SAVE_KEYS = tuple(k for k in KEYS if k not in ('assembly_kind','supply_to'))

def _header_key(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).casefold()

def _id(value):
    value = unicodedata.normalize('NFKC',value).strip()
    match = re.fullmatch(r'ID-([0-9]+)',value,re.IGNORECASE)
    return format_assembly_master_id(int(match[1])) if match else None

def _kind(value):
    key = _header_key(value)
    if key in ('','未設定','—','-','–'):
        return None
    if key == 'subassy': return 'Sub Assy'
    if key == 'assy': return 'Assy'
    raise ValueError('組立区分は Sub Assy または Assy を指定してください。')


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
    canonical = {_header_key(h):h for h in (*HEADERS,"工程ID")}
    header = [canonical.get(_header_key(h),h.strip()) for h in header]
    if len(set(header)) != len(header):
        raise ValueError('見出しが重複しています。')
    missing = [h for h in REQUIRED_HEADERS if h not in header]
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
        data = {k: row.get(h, '').strip() for h, k in zip(HEADERS, KEYS)}
        if not data['series'] or not data['process_name']:
            raise ValueError(f'{line}行目：機種と工程名は必須です。')
        for k, limit in [('process_order', 99990), ('lead_time_days', 3650), *[(k, 3650) for k in SCHEDULE_KEYS]]:
            value = data[k]
            if k in SCHEDULE_KEYS and value in ('', '未設定'):
                data[k] = None
                continue
            if not value.isdecimal() or not 0 <= int(value) <= limit:
                raise ValueError(f'{line}行目：{HEADERS[KEYS.index(k)]}は0～{limit}の整数を指定してください。')
            data[k] = int(value)
        source = row.get('工程ID', '').strip()
        data['source_id'] = _id(source) if source else ''
        if source and not data['source_id']:
            raise ValueError(f'{line}行目：工程IDはID-001形式または空欄にしてください。')
        try:
            data['assembly_kind'] = _kind(data['assembly_kind'])
        except ValueError as exc:
            raise ValueError(f'{line}行目：{exc}') from None
        target = data['supply_to']
        if _header_key(target) in ('', '未設定', '—', '-', '–'):
            data['supply_to'] = ''
        else:
            # Normalize only the ID portion; preserve an actual process name verbatim.
            match = re.fullmatch(r'([IiＩｉ][DdＤｄ][-－][0-9０-９]+)\s*(?:[/／]\s*(.+))?',target)
            if match:
                data['supply_to'] = _id(match[1]) + (' / '+match[2].strip() if match[2] else '')
        if data['supply_to'] and data['assembly_kind'] != 'Sub Assy':
            raise ValueError(f'{line}行目：供給先はSub Assyにのみ指定できます。')
        result.append(data)
    if not result:
        raise ValueError('登録対象がありません。')
    return result


def register_rows(conn, rows, *, skipped=None):
    """Skip duplicate identities; preserve existing rows and safely resolve file IDs."""
    if not rows:
        raise ValueError('登録対象がありません。')
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        seen = {}
        for mid, series, order, name in conn.execute('SELECT id, series, process_order, process_name FROM assembly_process_masters'):
            key=(series,order,name)
            seen[key]=mid if key not in seen else None
        existing = {format_assembly_master_id(r[0]): r[0] for r in conn.execute('SELECT id FROM assembly_process_masters')}
        duplicate_keys = set()
        duplicate_aliases = set()
        duplicate_ids = set()
        ids = []
        new_rows = []
        ignored = []
        aliases = {}
        for row in rows:
            key = tuple(row[k] for k in ('series', 'process_order', 'process_name'))
            source = row.get('source_id', '')
            if key in seen:
                target_id = seen[key]
                duplicate_keys.add(key)
                if target_id is not None: duplicate_ids.add(target_id)
                if source:
                    duplicate_aliases.add(source)
                    if source in aliases and aliases[source] != target_id:
                        raise ValueError(f'ファイル内工程IDが異なる工程に重複しています：{source}')
                    aliases[source] = target_id
                ignored.append(f'{key[0]} / {key[1]} / {key[2]}')
                continue
            if source and source in aliases:
                raise ValueError(f'ファイル内工程IDが重複しています：{source}')
            new_id = save_assembly_master(conn, **{k: row[k] for k in SAVE_KEYS}, _manage_transaction=False)
            ids.append(new_id)
            new_rows.append(row)
            seen[key] = new_id
            if source:
                aliases[source] = new_id
        # Classify all newly registered rows before resolving forward references.
        for row, new_id in zip(new_rows, ids):
            save_assembly_supply(conn, new_id, row.get('assembly_kind'), None, _manage_transaction=False)
        rejected = []
        for row, new_id in zip(new_rows, ids):
            target = row.get('supply_to', '')
            if not target:
                continue
            ref, sep, name = target.partition(' / ')
            # If an imported target was skipped as a duplicate, never change its
            # existing classification to satisfy a new Sub Assy.
            collision = (ref in duplicate_aliases or aliases.get(ref, existing.get(ref)) in duplicate_ids) if ref.startswith('ID-') else any(
                series == row['series'] and order > row['process_order'] and process_name == target
                for series,order,process_name in duplicate_keys)
            try:
                if ref.startswith('ID-'):
                    target_id = aliases.get(ref, existing.get(ref))
                    if target_id is None:
                        raise ValueError(f'供給先工程IDが見つかりません：{ref}')
                    if sep:
                        actual = conn.execute('SELECT process_name FROM assembly_process_masters WHERE id=?', (target_id,)).fetchone()
                        if not actual or actual[0] != name:
                            raise ValueError(f'供給先工程IDと工程名が一致しません：{target}')
                else:
                    candidates = conn.execute('SELECT id FROM assembly_process_masters WHERE series=? AND process_name=? AND assembly_kind=? AND process_order>?', (row['series'], target, 'Assy', row['process_order'])).fetchall()
                    if len(candidates) != 1:
                        raise ValueError(f'供給先Assyを一意に特定できません：{target}')
                    target_id = candidates[0][0]
                save_assembly_supply(conn, new_id, row.get('assembly_kind'), target_id, _manage_transaction=False)
            except ValueError as exc:
                if not collision:
                    raise
                # Only the newly inserted, unlinked Sub Assy is removed.
                # Valid unrelated rows and the conflicting existing master remain.
                conn.execute('DELETE FROM assembly_process_masters WHERE id=?',(new_id,))
                rejected.append(new_id)
                ignored.append(f"{row['series']} / {row['process_order']} / {row['process_name']}（重複供給先のため登録不可：{exc}）")
        ids = [mid for mid in ids if mid not in rejected]
    if skipped is not None:
        skipped.extend(ignored)
    return ids
