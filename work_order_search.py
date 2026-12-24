"""Read-only work order search; source identity is resolved by explicit links."""
import unicodedata
from item_master import has_table


def _normalize(value):
    return unicodedata.normalize('NFKC', str(value or '')).casefold()


def source_part_names(conn):
    names = {}
    for oid, name in conn.execute('''
        SELECT s.work_order_id, p.part_name FROM mes_work_order_sources s
        JOIN parts p ON p.id=s.part_id
        WHERE s.kind IN ('individual', 'individual_additional')
        UNION
        SELECT s.work_order_id, p.part_name FROM mes_work_order_sources s
        JOIN bulk_procurement_demands d ON d.bulk_order_id=s.bulk_order_id
        JOIN parts p ON p.id=d.part_id
        WHERE s.kind IN ('bulk', 'bulk_additional')
    '''):
        names.setdefault(oid, []).append(name)
    if has_table(conn,'item_masters') and has_table(conn,'mes_work_orders'):
        for oid,name in conn.execute('SELECT w.id,m.part_name FROM mes_work_orders w JOIN item_masters m ON m.part_no=w.part_no'):
            if not any(v and str(v).strip() for v in names.get(oid,())):
                names[oid]=[name]
    return names


def filter_work_orders(rows, source_labels, part_names, query):
    """Whitespace-separated terms are ANDed across searchable fields."""
    terms = _normalize(query).split()
    result = []
    for row in rows:
        fields = (row[1], source_labels.get(row[0], ''), row[2], *part_names.get(row[0], ()))
        searchable = tuple(map(_normalize, fields))
        if all(any(term in field for field in searchable) for term in terms):
            result.append(row)
    return result


def display_part_names(names):
    """Display distinct linked names; master names supplement missing linked names."""
    unique = sorted({str(name).strip() for name in names if name and str(name).strip()})
    return '、'.join(unique) if unique else '—'
