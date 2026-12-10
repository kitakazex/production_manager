"""Backward scheduling and explicit application for a single BOM part's normal procurement route."""
from procurement_conflicts import normal_procurement_filter
from datetime import date, datetime
from working_calendar import WorkingCalendar, CalendarCalculationError


class ProcurementScheduleError(ValueError):
    pass


def preview_procurement_schedule(conn, part_id, master_id):
    part = conn.execute('''SELECT pt.part_no, po.production_no, po.assembly_process,
        po.parts_completion_date FROM parts pt JOIN production_orders po
        ON po.id=pt.production_order_id WHERE pt.id=?''', (part_id,)).fetchone()
    master = conn.execute('SELECT part_no FROM route_masters WHERE id=?', (master_id,)).fetchone()
    if not part or not master or part[0] != master[0]:
        raise ProcurementScheduleError('対象部品と工程マスタの品番が一致しません。')
    try:
        finish = date.fromisoformat(part[3] or '')
    except (ValueError, TypeError):
        raise ProcurementScheduleError('所属する組立工程の部品集結日が未設定または不正です。先に組立日程を確定してください。') from None
    if finish.isoformat() != part[3]:
        raise ProcurementScheduleError('部品集結日をYYYY-MM-DD形式で設定してください。')
    try:
        calendar = WorkingCalendar.load(conn)
        finish = calendar.previous_working_day(finish)
    except CalendarCalculationError as exc:
        raise ProcurementScheduleError(str(exc)) from exc
    steps = conn.execute('''SELECT process_order, procurement_type, processing_details,
        vendor, lead_time_days FROM route_master_steps WHERE route_master_id=? ORDER BY process_order''', (master_id,)).fetchall()
    rows = conn.execute('''SELECT process_order, procurement_type, processing_details,
        vendor, due_date, status, planned_start_date FROM procurements WHERE part_id=?''' + normal_procurement_filter(conn) + ' ORDER BY process_order', (part_id,)).fetchall()
    if not steps:
        raise ProcurementScheduleError('工程マスタに工程がありません。')
    if [s[0] for s in steps] != [r[0] for r in rows]:
        raise ProcurementScheduleError('登録済み手配工程とマスタの工程順が一致しません。工程構成を確認してください。')
    result = []
    for index, (s, r) in enumerate(reversed(list(zip(steps, rows)))):
        seq, kind, detail, vendor, lt = s
        if tuple(s[1:3]) != tuple(r[1:3]):
            raise ProcurementScheduleError(f'工程{seq}：区分・加工内容がマスタと一致しません。対応関係を確認してください。')
        if type(lt) is not int or lt < 1:
            raise ProcurementScheduleError(f'工程{seq}：標準LTは1日以上に設定してください。')
        try:
            start, finish = calendar.backward_schedule(finish, lt)
            result.append((seq, kind, detail, r[3], lt, r[4] or '', start.isoformat(), finish.isoformat(), r[5], r[6] or ''))
            if index + 1 < len(steps):
                finish = calendar.previous_working_day(start)
        except CalendarCalculationError as exc:
            raise ProcurementScheduleError(str(exc)) from exc
    return tuple(part), list(reversed(result))


def ensure_procurement_plan_column(conn):
    if 'planned_start_date' not in {r[1] for r in conn.execute('PRAGMA table_info(procurements)')}:
        conn.execute('ALTER TABLE procurements ADD COLUMN planned_start_date TEXT')
        conn.commit()


def _snapshot(conn, part_id, master_id):
    queries = [
        ('SELECT po.* FROM production_orders po JOIN parts pt ON pt.production_order_id=po.id WHERE pt.id=?', part_id),
        ('SELECT * FROM parts WHERE id=?', part_id),
        ('SELECT * FROM route_masters WHERE id=?', master_id),
        ('SELECT * FROM route_master_steps WHERE route_master_id=? ORDER BY process_order,id', master_id),
        ('SELECT * FROM procurements WHERE part_id=?' + normal_procurement_filter(conn) + ' ORDER BY process_order,id', part_id),
    ]
    return tuple(tuple(tuple(r) for r in conn.execute(q, (v,))) for q,v in queries)


def prepare_procurement_schedule(conn, part_id, master_id):
    if conn.in_transaction:
        raise ProcurementScheduleError('別の更新処理が進行中です。再試算してください。')
    with conn:
        conn.execute('BEGIN')
        context, plan = preview_procurement_schedule(conn, part_id, master_id)
        snapshot = _snapshot(conn, part_id, master_id)
    return context, plan, snapshot


def apply_procurement_schedule(conn, part_id, master_id, expected):
    if conn.in_transaction:
        raise ProcurementScheduleError('別の更新処理が進行中です。再試算してください。')
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        return _apply_in_transaction(conn, part_id, master_id, expected)


def _apply_in_transaction(conn, part_id, master_id, expected):
    context, plan = preview_procurement_schedule(conn, part_id, master_id)
    if (context, plan, _snapshot(conn, part_id, master_id)) != expected:
        raise ProcurementScheduleError('試算後にデータが変更されました。再試算してください。')
    now = datetime.now().isoformat(timespec='seconds')
    changed = 0
    for row in plan:
        seq, _, _, _, _, old_due, start, due, status, old_start = row
        if (old_due, old_start) == (due, start):
            continue
        # Do not change an already performed operation in this first implementation.
        record = conn.execute('SELECT id, actual_received_date FROM procurements WHERE part_id=? AND process_order=?' + normal_procurement_filter(conn), (part_id, seq)).fetchone()
        if status != '未手配' or record[1]:
            raise ProcurementScheduleError(f'工程{seq}：手配済みまたは実績ありの工程は今回の一括反映対象外です。')
        conn.execute('UPDATE procurements SET planned_start_date=?, due_date=?, updated_at=? WHERE id=?', (start, due, now, record[0]))
        changed += 1
    return changed


def preview_production_procurement(conn, production_no=None, assembly_process=None):
    """Read-only batch preview. Never guess between multiple matching routes."""
    if conn.in_transaction:
        raise ProcurementScheduleError('別の更新処理が進行中です。')
    results = []
    with conn:
        conn.execute('BEGIN')
        parts = conn.execute('''SELECT pt.id, po.assembly_process, pt.part_no, pt.part_name,
            po.parts_completion_date, po.production_no FROM parts pt JOIN production_orders po
            ON po.id=pt.production_order_id WHERE (? IS NULL OR po.production_no=?)
            AND (? IS NULL OR po.assembly_process=?)
            ORDER BY po.production_no, po.assembly_process, pt.part_no, pt.id''', (production_no, production_no, assembly_process, assembly_process)).fetchall()
        for part in parts:
            part_id, assembly, number, name, target, prod_no = part
            item = dict(part_id=part_id, production_no=prod_no, assembly=assembly, part_no=number, part_name=name,
                        target=target or '', master='', plan=[], status='計算不可', reason='')
            masters = conn.execute('SELECT id, route_name FROM route_masters WHERE part_no=? ORDER BY id', (number,)).fetchall()
            if not masters:
                item['reason'] = '品番工程マスタ未登録'
            else:
                matches = []
                errors = []
                for master_id, route_name in masters:
                    try:
                        context, plan = preview_procurement_schedule(conn, part_id, master_id)
                        matches.append((route_name, plan, master_id, (context, plan, _snapshot(conn, part_id, master_id))))
                    except ProcurementScheduleError as exc:
                        errors.append(f'{route_name}: {exc}')
                if len(matches) == 1:
                    item['master'], item['plan'], item['master_id'], item['expected'] = matches[0]
                    actual = dict(conn.execute('SELECT process_order, actual_received_date FROM procurements WHERE part_id=?' + normal_procurement_filter(conn), (part_id,)).fetchall())
                    protected = [str(r[0]) for r in item['plan'] if (r[5], r[9]) != (r[7], r[6]) and (r[8] != '未手配' or actual.get(r[0]))]
                    item['status'] = '要確認' if protected else '計算成功'
                    if protected:
                        item['reason'] = '変更対象に手配済み・実績ありの工程: ' + ', '.join(protected)
                    elif not any((r[5], r[9]) != (r[7], r[6]) for r in item['plan']):
                        item['reason'] = '変更なし（既存日程と試算結果が一致）'
                elif matches:
                    item['status'] = '要確認'
                    item['reason'] = '適合マスタが複数あります。個別試算で選択してください。'
                else:
                    item['reason'] = ' / '.join(errors)
            results.append(item)
    return results


def apply_production_procurement(conn, results):
    """Apply selected successful previews atomically; never write excluded parts."""
    if conn.in_transaction:
        raise ProcurementScheduleError('別の更新処理が進行中です。再試算してください。')
    if not results or any(r['status'] != '計算成功' for r in results):
        raise ProcurementScheduleError('反映可能な部品を選択してください。')
    if len({r['part_id'] for r in results}) != len(results):
        raise ProcurementScheduleError('反映対象が重複しています。')
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        changed_parts = changed_steps = 0
        for r in results:
            # A new or modified alternative route may invalidate the automatic choice.
            routes = conn.execute('SELECT id FROM route_masters WHERE part_no=? ORDER BY id', (r['part_no'],)).fetchall()
            matches = []
            for (mid,) in routes:
                try:
                    preview_procurement_schedule(conn, r['part_id'], mid)
                    matches.append(mid)
                except ProcurementScheduleError:
                    pass
            if matches != [r['master_id']]:
                raise ProcurementScheduleError(f"{r['part_no']}：適合マスタが変化しました。再試算してください。")
            try:
                count = _apply_in_transaction(conn, r['part_id'], r['master_id'], r['expected'])
            except ProcurementScheduleError as exc:
                raise ProcurementScheduleError(f"{r['part_no']}：{exc}") from exc
            changed_parts += bool(count)
            changed_steps += count
        return changed_parts, changed_steps


def ensure_procurement_instruction_columns(conn):
    """Keep legacy due_date untouched; new dates start unset."""
    with conn:
        conn.execute('BEGIN')
        columns = {r[1] for r in conn.execute('PRAGMA table_info(procurements)')}
        for field in ('requested_due_date', 'response_due_date'):
            if field not in columns:
                conn.execute(f'ALTER TABLE procurements ADD COLUMN {field} TEXT')

def response_delay(requested, response):
    """Positive means later than requested, not an actual receipt delay."""
    try:
        days = (date.fromisoformat(response or '') - date.fromisoformat(requested or '')).days
    except (TypeError, ValueError):
        return ''
    return f'{days:+d}' if days else '0'
