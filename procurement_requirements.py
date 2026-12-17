"""Read-only cross-production BOM demand search (not net requirements or allocation)."""
from datetime import date


def search_requirements(conn, *, production_no='', series='', assembly='', part='', date_from=None, date_to=None):
    for value in (date_from, date_to):
        if value is not None:
            date.fromisoformat(value)
    if date_from and date_to and date_from > date_to:
        raise ValueError('部品集結日の開始日は終了日以前にしてください。')
    sql = '''SELECT pt.id, po.id, po.production_no, po.series, po.assembly_process,
        pt.part_no, pt.part_name, pt.quantity, pt.drawing_no, pt.material,
        po.parts_completion_date, po.state, l.master_id,
        (SELECT COUNT(*) FROM procurements pr WHERE pr.part_id=pt.id AND pr.is_additional=0),
        (SELECT COUNT(*) FROM procurements pr WHERE pr.part_id=pt.id AND pr.is_additional=0 AND pr.status <> '未手配')
        FROM parts pt JOIN production_orders po ON po.id=pt.production_order_id
        LEFT JOIN assembly_plan_master_links l ON l.production_order_id=po.id
        WHERE 1=1'''
    args = []
    for term, columns in [(production_no, ('po.production_no',)), (series, ('po.series',)),
                          (assembly, ('po.assembly_process', "CASE WHEN l.master_id IS NOT NULL THEN printf('ID-%03d', l.master_id) ELSE '' END")), (part, ('pt.part_no','pt.part_name'))]:
        term = term.strip().lower()
        if term:
            sql += ' AND (' + ' OR '.join(f'instr(lower({col}), ?) > 0' for col in columns) + ')'
            args.extend([term]*len(columns))
    if date_from:
        sql += ' AND date(po.parts_completion_date) >= ?'; args.append(date_from)
    if date_to:
        sql += ' AND date(po.parts_completion_date) <= ?'; args.append(date_to)
    sql += ' ORDER BY pt.part_no, po.parts_completion_date IS NULL, po.parts_completion_date, po.production_no, po.assembly_process, pt.id'
    return [tuple(row) for row in conn.execute(sql, args)]


def load_requirement_schedules(conn, part_ids):
    """Read stored plan dates only; never recalculate from current route masters."""
    ids = list(dict.fromkeys(part_ids))
    schedules = {pid: [] for pid in ids}
    for offset in range(0, len(ids), 500):
        batch = ids[offset:offset+500]
        placeholders = ','.join('?' for _ in batch)
        for row in conn.execute(f'''SELECT part_id, process_order, procurement_type,
            processing_details, vendor, planned_start_date, due_date, is_additional, route_id, additional_quantity
            FROM procurements WHERE part_id IN ({placeholders})
            ORDER BY part_id, is_additional, route_id, process_order, id''', batch):
            schedules[row[0]].append(tuple(row[1:]))
    return schedules


def operation_working_days(step, calendar):
    """Inclusive working days in stored dates; no reconstruction of historical LT."""
    try:
        a, b = (date.fromisoformat(v) for v in step[4:6])
        if a > b:
            return None
        return calendar.count_working_days(a, b)
    except (ValueError, TypeError):
        return None


def requirement_delivery_deadline(target, calendar):
    try:
        return calendar.previous_working_day(date.fromisoformat(target or ""))
    except (ValueError, TypeError):
        return None


def summarize_requirement_schedule(steps, target, calendar):
    """Start of first operation; sum of inclusive working days in stored operation dates.

    Missing or invalid endpoints prevent a total. Gaps/overlaps are flagged,
    not silently repaired. The current calendar is a comparison basis, not historical provenance.
    """
    # A BOM demand schedule describes its ordinary route, not parallel additional routes.
    steps = [step for step in steps if len(step) < 7 or not step[6]]
    if not steps:
        return None, None, '工程未登録'
    parsed = []
    missing = invalid = False
    for step in steps:
        pair = []
        for value in step[4:6]:
            if value is None or value == '':
                missing = True; pair.append(None)
            else:
                try:
                    pair.append(date.fromisoformat(value))
                except (ValueError, TypeError):
                    invalid = True; pair.append(None)
        a, b = pair
        if a is not None and b is not None and b < a:
            invalid = True
        parsed.append((a, b))
    first = parsed[0][0]
    start = first.isoformat() if first is not None else None
    if invalid:
        return start, None, '日程不正'
    if missing:
        return start, None, '一部設定' if any(d is not None for pair in parsed for d in pair) else '未設定'
    total = sum(calendar.count_working_days(a,b) for a,b in parsed)
    issues = []
    if any(not calendar.is_working_day(d) for pair in parsed for d in pair):
        issues.append('非稼働日端点要確認')
    if any(a2 <= b1 or calendar.count_working_days(b1, a2) != int(calendar.is_working_day(b1)) + 1
           for (_,b1),(a2,_) in zip(parsed,parsed[1:])):
        issues.append('工程間隔要確認')
    deadline = requirement_delivery_deadline(target, calendar)
    if deadline is None:
        issues.append('納品期限算出不可')
    elif parsed[-1][1] > deadline:
        issues.append('納品期限超過')
    return start, total, '／'.join(issues) if issues else '現カレンダー適合'


def load_standard_lead_times(conn, part_numbers):
    """Current master totals, independent of stored procurement dates."""
    result = {}
    for number in dict.fromkeys(part_numbers):
        masters = conn.execute('SELECT id FROM route_masters WHERE part_no=?', (number,)).fetchall()
        if len(masters) != 1:
            result[number] = (None, 'マスタ複数' if masters else 'マスタ未登録')
            continue
        values = [r[0] for r in conn.execute('SELECT lead_time_days FROM route_master_steps WHERE route_master_id=?', (masters[0][0],))]
        if not values or any(type(v) is not int or v < 1 for v in values):
            result[number] = (None, '標準LT未設定・不正' if values else 'マスタ工程なし')
        else:
            result[number] = (sum(values), '単一マスタ')
    return result
