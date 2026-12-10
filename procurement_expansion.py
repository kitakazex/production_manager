"""Read-only preview and atomic, selected-part route expansion."""
from datetime import datetime
from procurement_conflicts import active_bulk_number, protection_reasons, normal_procurement_filter

class ExpansionError(ValueError):
    pass


def _rows(conn, sql, args):
    cur = conn.execute(sql, args)
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur]


def _inspect(conn, part_id, force=False, master_id=None):
    parts = _rows(conn, 'SELECT pt.*, po.production_no, po.assembly_process FROM parts pt JOIN production_orders po ON po.id=pt.production_order_id WHERE pt.id=?', (part_id,))
    if not parts:
        raise ExpansionError('対象部品がありません。')
    p = parts[0]
    masters = _rows(conn, 'SELECT * FROM route_masters WHERE part_no=? ORDER BY id', (p['part_no'],))
    if master_id is not None:
        masters = [m for m in masters if m['id'] == master_id]
    old = _rows(conn, 'SELECT * FROM procurements WHERE part_id=?' + normal_procurement_filter(conn) + ' ORDER BY process_order,id', (part_id,))
    routes = [(m, _rows(conn, 'SELECT * FROM route_master_steps WHERE route_master_id=? ORDER BY process_order,id', (m['id'],))) for m in masters]
    result = dict(part_id=part_id, production_no=p['production_no'], assembly=p['assembly_process'], part_no=p['part_no'], part_name=p['part_name'], master='', steps=[], old=old, status='要確認', reason='', action=None, snapshot=(p, routes, old), force=force, master_id=master_id)
    bulk = active_bulk_number(conn, part_id)
    if force and bulk:
        result.update(status='対象外', reason=f'まとめ手配 {bulk} の構成元：強制再展開不可。構成編集・計画取消を確認してください。'); return result
    if not routes:
        result.update(status='対象外', reason='品番工程マスタ未登録'); return result
    if len(routes) != 1:
        result.update(reason='マスタが複数あります。個別適用で選択してください。'); return result
    master, steps = routes[0]
    result.update(master=master['route_name'], steps=steps)
    if not steps:
        result.update(status='対象外', reason='マスタに工程がありません。'); return result
    if force and old:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        related = {}
        for table, key, value in [('mes_work_orders', 'part_no', p['part_no']), ('manufacturing_steps', 'part_id', part_id), ('part_flow_milestones', 'part_id', part_id)]:
            if table in tables:
                related[table] = _rows(conn, f'SELECT * FROM {table} WHERE {key}=? ORDER BY rowid', (value,))
        warnings = []
        for key, label in [('status','手配状態'), ('issue_date','発行日'), ('requested_due_date','指示納期'), ('response_due_date','回答納期'), ('actual_received_date','入荷日')]:
            if any((r.get(key) not in (None, '', '未手配') if key == 'status' else bool(r.get(key))) for r in old):
                warnings.append(label + 'あり')
        for table, label in [('mes_work_orders','同一品番のMES製作指示'), ('manufacturing_steps','加工工程情報'), ('part_flow_milestones','部品フロー情報')]:
            if related.get(table): warnings.append(label + 'あり（別テーブルに残存）')
        result['snapshot'] = (p, routes, old, related)
        protected = sorted({label for r in old for label in protection_reasons(r)})
        if protected or _has_execution(conn, part_id):
            result.update(status="対象外", reason="進行済み情報を保護：" + "、".join(protected or ["加工・入出庫実績"]) + "。強制再展開不可。")
            return result
        result.update(status='強制再展開', action='force', reason=f'通常手配の既存{len(old)}工程を削除し再展開（計画日程・発注先・備考等も置換）' + ('／注意：' + '、'.join(warnings) if warnings else ''))
        return result
    # process_order is the existing unique slot within a part, not a master ID.
    # Preserve the legacy empty placeholder exception; it is not a real route step.
    if len(old) == 1:
        r = old[0]
        if (r['process_order'] == 10 and r['procurement_type'] == '加工' and r['processing_details'] == '初期手配' and r['status'] == '未手配' and not any(r.get(k) for k in ('vendor','notes','due_date','issue_date','actual_received_date','planned_start_date','requested_due_date','response_due_date'))):
            if _has_execution(conn, part_id):
                result.update(reason='加工・入出庫実績があるため個別確認が必要です。'); return result
            result.update(status='展開可能', action='replace', reason='空の初期手配を置換'); return result
    by_order = {r['process_order']: r for r in old}
    missing = [s for s in steps if s['process_order'] not in by_order]
    conflicts = [s['process_order'] for s in steps if s['process_order'] in by_order and any(s[k] != by_order[s['process_order']][k] for k in ('procurement_type','processing_details'))]
    result['steps'] = missing
    if conflicts:
        result.update(status='工程競合', reason=f"同一工程順の内容が異なります：{', '.join(map(str,conflicts))}。既存工程を維持し個別確認。")
        return result
    if not missing:
        result.update(status='展開済み', reason='既存工程を維持'); return result
    if old and (any(r['status'] != '未手配' or r.get('issue_date') or r.get('actual_received_date') for r in old) or _has_execution(conn, part_id)):
        result.update(status='要確認', reason='手配・加工・入出庫が進行済みのため個別確認'); return result
    result.update(status='不足工程あり' if old else '展開可能', action='add', reason='不足工程のみ追加' if old else '新規展開')
    return result


def _has_execution(conn, part_id):
    # These legacy execution tables are optional in older databases.
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if 'manufacturing_steps' in tables:
        cols = {r[1] for r in conn.execute('PRAGMA table_info(manufacturing_steps)')}
        condition = "progress_percent > 0 OR completed_on IS NOT NULL"
        if 'work_state' in cols:
            condition += " OR COALESCE(work_state,'未着手') != '未着手'"
        if conn.execute(f'SELECT 1 FROM manufacturing_steps WHERE part_id=? AND ({condition}) LIMIT 1',(part_id,)).fetchone():
            return True
    return 'part_flow_milestones' in tables and bool(conn.execute('SELECT 1 FROM part_flow_milestones WHERE part_id=? LIMIT 1',(part_id,)).fetchone())


def preview_expansion(conn, production_no, assembly=None, force=False, part_id=None, master_id=None):
    if conn.in_transaction:
        raise ExpansionError('別の更新処理が進行中です。')
    with conn:
        conn.execute('BEGIN')
        ids = conn.execute('SELECT pt.id FROM parts pt JOIN production_orders po ON po.id=pt.production_order_id WHERE (? IS NULL OR po.production_no=?) AND (? IS NULL OR po.assembly_process=?) AND (? IS NULL OR pt.id=?) ORDER BY po.production_no,po.assembly_process,pt.part_no,pt.id', (production_no, production_no, assembly, assembly, part_id, part_id)).fetchall()
        return [_inspect(conn, r[0], force, master_id) for r in ids]


def apply_expansion(conn, selected):
    if conn.in_transaction or not selected or len({r['part_id'] for r in selected}) != len(selected):
        raise ExpansionError('展開対象または更新状態が不正です。')
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        added = replaced = 0
        for expected in selected:
            current = _inspect(conn, expected['part_id'], expected['force'], expected['master_id'])
            if current != expected or current['action'] not in ('add','replace','force'):
                raise ExpansionError(f"{expected['part_no']}：確認後にデータが変更されたか、展開対象外です。再確認してください。")
            if current['action'] == 'replace':
                conn.execute('DELETE FROM procurements WHERE id=?', (current['old'][0]['id'],)); replaced += 1
            if current['action'] == 'force':
                for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"):
                    quoted = '"' + table.replace('"', '""') + '"'
                    if any(fk[2].lower() == 'procurements' for fk in conn.execute(f'PRAGMA foreign_key_list({quoted})')):
                        raise ExpansionError('手配工程への参照制約が存在するため、強制再展開を中止します。')
                conn.execute('DELETE FROM procurements WHERE part_id=?' + normal_procurement_filter(conn), (current['part_id'],)); replaced += 1
            now = datetime.now().isoformat(timespec='seconds')
            for s in current['steps']:
                conn.execute("INSERT INTO procurements(part_id,process_order,procurement_type,processing_details,vendor,status,notes,created_at,updated_at) VALUES(?,?,?,?,?,'未手配',?,?,?)", (current['part_id'],s['process_order'],s['procurement_type'],s['processing_details'],s['vendor'],s['notes'],now,now)); added += 1
        return len(selected), added, replaced
