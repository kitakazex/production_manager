"""Assembly scheduling: preview and explicit transactional application."""
from datetime import date, datetime
from working_calendar import WorkingCalendar, CalendarCalculationError
from assembly_plan_expansion import preview_assembly_plan, AssemblyExpansionError

SETTINGS = ('collection_gap_days', 'issue_lead_days', 'assembly_gap_days')
FIELDS = ('parts_completion_date', 'parts_issue_start_date', 'parts_issue_end_date', 'assembly_start_date')


def schedule_context(conn, anchor_id):
    anchor, rows, masters, links = preview_assembly_plan(conn, anchor_id)
    master_ids = {m['id'] for m in masters}
    if any(links.get(r['id']) not in master_ids for r in rows):
        raise AssemblyExpansionError('未対応または別機種の工程があります。対応関係を確認してください。')
    by_master = {links[r['id']]: r for r in rows}
    if set(by_master) != master_ids:
        raise AssemblyExpansionError('不足工程があります。先に組立工程マスタから展開してください。')
    if len({m['process_order'] for m in masters}) != len(masters):
        raise AssemblyExpansionError('標準工程順が重複しています。並行工程は今回の計算対象外です。')
    for m in masters:
        if type(m['lead_time_days']) is not int or m['lead_time_days'] < 1:
            raise AssemblyExpansionError(f"{m['process_name']}：標準LTは1日以上が必要です。")
    return anchor, by_master, masters


def preview_assembly_schedule(conn, anchor_id, final_due=None, settings=None):
    anchor, by_master, masters = schedule_context(conn, anchor_id)
    if final_due is None:
        last = by_master[masters[-1]['id']]
        customer_dates = {r['due_date'] for r in by_master.values() if r['due_date']}
        default = last['assembly_finish_date'] or (next(iter(customer_dates)) if len(customer_dates) == 1 else None)
        return anchor['production_no'], default
    try:
        finish = date.fromisoformat(final_due)
        if finish.isoformat() != final_due:
            raise ValueError
    except (ValueError, TypeError):
        raise AssemblyExpansionError('最終工程納期をYYYY-MM-DD形式で指定してください。') from None
    result = []
    try:
        calendar = WorkingCalendar.load(conn)
        finish = calendar.previous_working_day(finish, inclusive=True)
        for m in reversed(masters):
            row = by_master[m['id']]
            stored = tuple(m[k] for k in SETTINGS)
            vals = settings.get(m['id']) if settings is not None else stored
            if vals is None or len(vals) != 3 or any(type(v) is not int or not 0 <= v <= 3650 for v in vals):
                raise AssemblyExpansionError(f"{m['process_name']}：日程設定は0～3650日の整数を指定してください。")
            a,b,c = vals
            start, finish = calendar.backward_schedule(finish, m['lead_time_days'])
            issue_end = calendar.add_working_days(start, -c)
            issue_start = calendar.add_working_days(issue_end, -max(0,b-1))
            parts = calendar.add_working_days(issue_start, -a)
            result.append(dict(id=row['id'], master_id=m['id'], order=m['process_order'], name=m['process_name'], lt=m['lead_time_days'],
                process=row['assembly_process'], old_due=row['due_date'], old_finish=row['assembly_finish_date'], due=finish.isoformat(), stored=stored, settings=tuple(vals),
                old_dates=tuple(row[k] for k in FIELDS), dates=tuple(d.isoformat() for d in (parts,issue_start,issue_end,start))))
            if m is not masters[0]:
                finish = calendar.previous_working_day(start)
    except CalendarCalculationError as exc:
        raise AssemblyExpansionError(str(exc)) from exc
    except OverflowError:
        raise AssemblyExpansionError('逆算日が日付の有効範囲を超えています。') from None
    return list(reversed(result))


def apply_assembly_schedule(conn, anchor_id, final_due, settings, expected, save_missing=True):
    """Save five internal planned dates; customer due date is intentionally untouched."""
    if conn.in_transaction:
        raise AssemblyExpansionError('別の更新処理が進行中です。再試算してください。')
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        if preview_assembly_schedule(conn, anchor_id, final_due, settings) != expected:
            raise AssemblyExpansionError('試算後にデータが変更されました。再試算してください。')
        now = datetime.now().isoformat(timespec='seconds')
        for r in expected:
            if r['dates'] != r['old_dates'] or r['due'] != r['old_finish']:
                conn.execute('UPDATE production_orders SET parts_completion_date=?, parts_issue_start_date=?, parts_issue_end_date=?, assembly_start_date=?, assembly_finish_date=?, updated_at=? WHERE id=?', (*r['dates'], r['due'], now, r['id']))
            if save_missing and None in r['stored']:
                conn.execute('UPDATE assembly_process_masters SET collection_gap_days=COALESCE(collection_gap_days,?), issue_lead_days=COALESCE(issue_lead_days,?), assembly_gap_days=COALESCE(assembly_gap_days,?), updated_at=? WHERE id=?', (*r['settings'], now, r['master_id']))
