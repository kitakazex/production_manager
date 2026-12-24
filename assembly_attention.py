"""組立工程の注意判定と未納・納品未確認部品の抽出（参照のみ）。"""
from collections import defaultdict
from datetime import date

RECEIVED_STATES = frozenset(('納入済', '検査済', '入庫済', '入庫', '入庫確認済', '入庫済（確認）', '出庫準備', '出庫済'))


def is_past(value, today):
    try:
        return date.fromisoformat(value) < today
    except (ValueError, TypeError):
        return False


def assembly_alerts(row, pending_count, today, pending_sub_count=0):
    """(label, scheduled date, severe) for outstanding assembly issues."""
    alerts = []
    if row['state'] in ('計画', '未着手') and is_past(row['assembly_start_date'], today):
        alerts.append(('要注意：組立着手遅れ', row['assembly_start_date'], False))
    if pending_count and is_past(row['parts_completion_date'], today):
        alerts.append((f'要注意：部品集結遅れ（{pending_count}件）', row['parts_completion_date'], False))
    if pending_sub_count and is_past(row['parts_completion_date'], today):
        alerts.append((f'要注意：Sub Assy集結遅れ（{pending_sub_count}件）', row['parts_completion_date'], False))
    finish = row['assembly_finish_date'] if 'assembly_finish_date' in row.keys() else None
    if row['state'] != '完了' and is_past(finish, today):
        alerts.append(('遅延：組立完了予定超過', finish, True))
    return tuple(alerts)


def assembly_warning(row, pending_count, today, pending_sub_count=0):
    return '／'.join(label for label, _, _ in assembly_alerts(row, pending_count, today, pending_sub_count))


def pending_parts(tree_rows, covered, issued=None, *, include_issued=False, include_unissued=False):
    """最終手配工程の物流状態で判定し、工程完了とは区別する。

    まとめ手配は未連携のため納品未確認とする。追加手配も別経路として確認する。
    """
    parts = defaultdict(list)
    for row in tree_rows:
        if row['part_id'] is not None:
            parts[row['part_id']].append(row)
    by_order = defaultdict(list)
    for pid, rows in parts.items():
        first = rows[0]
        groups = defaultdict(list)
        for row in rows:
            if row['procurement_id'] is not None:
                groups[row['route_id'] or 0].append(row)
        checks = []
        if pid in covered:
            quantity=first['quantity']
            supplied=(issued or {}).get(pid,0)
            if type(quantity) is not int or quantity<=0 or supplied<quantity:
                checks.append(('通常',f'まとめ手配・出庫 {supplied}/{quantity}個'))
            elif include_issued:
                checks.append(('通常',f'まとめ手配・出庫済 {supplied}/{quantity}個'))
        elif not groups.get(0):
            checks.append(('通常', '手配なし'))
        for route, operations in sorted(groups.items()):
            if route == 0 and pid in covered:
                continue
            last = max(operations, key=lambda r: (r['process_order'], r['procurement_id']))
            if (last['procurement_status'] not in RECEIVED_STATES or
                    (include_unissued and last['procurement_status'] != '出庫済')):
                label = '通常' if route == 0 else f'追加(ID:{route})'
                checks.append((label, last['procurement_status'] or '未手配'))
        if checks:
            by_order[first['order_id']].append({'part_id': pid, 'part_no': first['part_no'],
                'part_name': first['part_name'], 'quantity': first['quantity'], 'checks': checks})
    return dict(by_order)


def pending_sub_assys(conn, orders, *, include_unissued=False):
    """Read-only candidates using the same supply identity rules as completion.
    An absent/ambiguous planned source is a warning, never a guessed jump target.
    """
    from assembly_completion import required_sub_sources, _plans
    from assembly_supply_actuals import supply_records, resolve_supply_target
    from assembly_master_store import format_assembly_master_id
    records=supply_records(conn)
    result={}
    # Cache plan groups for all rows of a serial/model.
    groups={}
    for row in orders:
        oid=row['id']
        key=(row['series'],row['production_no'])
        if key not in groups:
            groups[key]=_plans(conn,oid)
        masters,plans=groups[key]
        sources,missing=required_sub_sources(conn,oid,masters,plans,records)
        items=[]
        for m in missing:
            items.append(dict(order_id=None,code=format_assembly_master_id(m.id),
                              name=m.label,state='供給工程未確定',stage='未確認',reason=m.error))
        for sid,p in sorted(sources.items()):
            saved=records.get(sid)
            stage=saved[1] if saved else '納入前'
            reason=''
            try:
                if not saved and resolve_supply_target(conn,sid)!=oid:
                    raise ValueError('供給先が一致しません。')
            except ValueError as exc:
                reason=str(exc)
            if stage in RECEIVED_STATES and p[2]=='完了' and not reason and (not include_unissued or stage=='出庫済'):
                continue
            name=masters.get(p[3],(None,None,None,p[1]))[3]
            items.append(dict(order_id=sid,code=p[1],name=name,state=p[2],stage=stage,
                              reason=reason or ('組立未完了' if p[2]!='完了' else '未出庫' if stage in RECEIVED_STATES else '納品未確認')))
        if items: result[oid]=items
    return result
