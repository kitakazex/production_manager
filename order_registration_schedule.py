"""Read-only registration preview using standard assembly route and working calendar."""
from datetime import date
from assembly_schedule import SETTINGS, FIELDS, AssemblyExpansionError
from assembly_master_store import format_assembly_master_id
from working_calendar import WorkingCalendar, CalendarCalculationError


def preview_registration(conn, series, process, due, gaps):
    masters = list(conn.execute('SELECT * FROM assembly_process_masters WHERE series=? ORDER BY process_order,id', (series,)))
    if not masters or len({m['process_order'] for m in masters}) != len(masters):
        raise AssemblyExpansionError('組立工程マスタが未登録、または工程順が重複しています。')
    if process not in [format_assembly_master_id(m['id']) for m in masters]:
        raise AssemblyExpansionError('組立工程マスタから工程を選択してください。')
    if len(gaps)!=3 or any(type(v) is not int or not 0<=v<=3650 for v in gaps):
        raise AssemblyExpansionError('準備日数は0～3650日の整数を指定してください。')
    try:
        customer = date.fromisoformat(due or '')
        cal = WorkingCalendar.load(conn)
        ship = cal.add_working_days(cal.previous_working_day(customer, inclusive=True), -gaps[0])
        witness = cal.add_working_days(ship, -gaps[1])
        finish = cal.add_working_days(witness, -gaps[2])
        for m in reversed(masters):
            vals = [m[k] for k in SETTINGS]
            if any(type(v) is not int or not 0<=v<=3650 for v in vals) or type(m['lead_time_days']) is not int or m['lead_time_days']<1:
                raise AssemblyExpansionError(f"{m['process_name']}：標準LT・準備日程を確認してください。")
            a,b,c = vals
            start, end = cal.backward_schedule(finish,m['lead_time_days'])
            issue_end = cal.add_working_days(start,-c)
            issue_start = cal.add_working_days(issue_end,-max(0,b-1))
            parts = cal.add_working_days(issue_start,-a)
            if format_assembly_master_id(m['id']) == process:
                result = dict(zip(FIELDS, (d.isoformat() for d in (parts,issue_start,issue_end,start))))
                result['assembly_finish_date'] = end.isoformat()
                # Final product milestones belong only to final assembly row.
                if m['id']==masters[-1]['id']:
                    result.update(witness_date=witness.isoformat(), shipping_date=ship.isoformat())
                return result
            finish = cal.previous_working_day(start)
    except (CalendarCalculationError, ValueError, OverflowError) as exc:
        raise AssemblyExpansionError(str(exc) or '顧客納期を確認してください。') from exc
