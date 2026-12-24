"""Prepare common-master file imports for the existing confirmation dialog."""
import csv
import io
import unicodedata

def _key(value):
    return unicodedata.normalize('NFKC',str(value)).strip()

def choice_import_text(frame, headers):
    """Align columns by header, allowing the former generic name header."""
    mapping = {_key(h): h for h in headers}
    mapping['名称'] = headers[0]
    positions = {}
    for i, column in enumerate(frame.columns):
        key = mapping.get(_key(column))
        if key is None:
            raise ValueError(f'未対応の見出し：{column}')
        if key in positions:
            raise ValueError(f'見出しが重複しています：{key}')
        positions[key] = i
    if headers[0] not in positions:
        raise ValueError(f'見出し「{headers[0]}」が必要です。')
    buffer = io.StringIO(newline='')
    writer = csv.writer(buffer, delimiter='\t')
    writer.writerow(headers)
    for row in frame.itertuples(index=False, name=None):
        writer.writerow([row[positions[h]] if h in positions else '' for h in headers])
    return buffer.getvalue()
