"""Pure helpers for the editable tabular entry dialog."""
import csv
import io
import unicodedata


def header_key(value):
    return unicodedata.normalize("NFKC", str(value)).strip().casefold()


def decode_cells(text, *, delimiter=None):
    """Excel TSV (including quoted multiline cells), or CSV."""
    if delimiter is None:
        # Look at the heading, not commas in subsequent Excel cell values.
        first_line = text.splitlines()[0] if text.splitlines() else ''
        delimiter = '\t' if '\t' in first_line or ',' not in first_line else ','
    rows = list(csv.reader(io.StringIO(text), delimiter=delimiter, strict=True))
    if not any(any(c.strip() for c in row) for row in rows):
        raise ValueError("貼り付けデータがありません。")
    return rows


def headed_cells(text, fixed_headers=None, aliases=None):
    rows = decode_cells(text)
    headers = [h.strip().lstrip('\ufeff') for h in rows[0]]
    keys = [header_key(h) for h in headers]
    if not all(keys) or len(set(keys)) != len(keys):
        raise ValueError("見出しの空欄・重複を確認してください。")
    if header_key("参照専用（取込不可）") in keys:
        raise ValueError("実績参照専用のシートは取り込めません。")
    data = [r for r in rows[1:] if any(v.strip() for v in r)]
    if any(len(r) != len(headers) for r in data):
        raise ValueError("見出しとデータの列数が異なります。")
    if fixed_headers is None:
        return headers, data
    mapping = {header_key(h): h for h in fixed_headers}
    for h, names in (aliases or {}).items():
        mapping.update({header_key(n): h for n in names})
    targets = [mapping.get(k) for k in keys]
    if None in targets or len(set(targets)) != len(targets):
        raise ValueError("未対応または重複する見出しがあります。")
    return list(fixed_headers), [
        [r[targets.index(h)] if h in targets else '' for h in fixed_headers]
        for r in data]


def encode_cells(headers, rows, *, delimiter='\t'):
    buf = io.StringIO(newline='')
    writer = csv.writer(buf, delimiter=delimiter)
    writer.writerow(headers)
    writer.writerows(r for r in rows if any(v.strip() for v in r))
    return buf.getvalue()
