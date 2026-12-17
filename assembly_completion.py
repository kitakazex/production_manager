"""Preview and atomically report assembly completion with explicit deemed issue."""
from dataclasses import dataclass
from datetime import datetime

from assembly_master_store import format_assembly_master_id
from assembly_supply_actuals import supply_records, resolve_supply_target, write_supply_stage
from progress_logistics import canonical_stage, validate_stage, set_stage, STAGES
from procurement_conflicts import active_bulk_number, check_individual_progress, check_progress_preserved
from progress_linked_rollback import linked_operation
from progress_quantity_projection import procurement_quantities
from work_order_deliveries import delivery_summary

@dataclass(frozen=True)
class IssueItem:
    kind: str
    id: int
    target: int
    label: str
    status: str
    error: str = ''

def available(conn):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='assembly_supply_actuals'").fetchone())

def ensure_completion_history(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS assembly_deemed_issue_history(
        id INTEGER PRIMARY KEY, assembly_order_id INTEGER NOT NULL,
        kind TEXT NOT NULL, supply_id INTEGER NOT NULL, old_state TEXT NOT NULL,
        new_state TEXT NOT NULL, reported_at TEXT NOT NULL)""")
    conn.execute("""CREATE TRIGGER IF NOT EXISTS protect_assembly_issued_part
        BEFORE UPDATE OF status ON procurements
        WHEN OLD.status='出庫済' AND NEW.status!='出庫済' AND EXISTS(
            SELECT 1 FROM parts pt JOIN production_orders po ON po.id=pt.production_order_id
            WHERE pt.id=OLD.part_id AND po.state='完了')
        BEGIN SELECT RAISE(ABORT,'先に供給先の組立完了を巻き戻してください。'); END""")
    conn.commit()

def guard_plan_state(conn, old, new):
    if available(conn) and old != new and (old=='完了' or new=='完了'):
        raise ValueError('組立の完了・巻き戻しは組立実績タブから報告してください。')

def _plans(conn, order_id):
    order = conn.execute('SELECT series,production_no FROM production_orders WHERE id=?',(order_id,)).fetchone()
    if order is None: raise ValueError('組立工程が見つかりません。')
    masters = {r[0]:tuple(r) for r in conn.execute('SELECT id,assembly_kind,supply_to_master_id,process_name FROM assembly_process_masters WHERE series=?',(order[0],))}
    codes = {format_assembly_master_id(i):i for i in masters}
    plans = [(r[0],r[1],r[2],r[3] if r[3] is not None else codes.get(r[1])) for r in conn.execute(
        """SELECT p.id,p.assembly_process,p.state,l.master_id FROM production_orders p
           LEFT JOIN assembly_plan_master_links l ON l.production_order_id=p.id
           WHERE p.series=? AND p.production_no=?""",tuple(order))]
    return masters,plans

def _part_items(conn, oid):
    result=[]
    for pid,no,qty in conn.execute('SELECT id,part_no,quantity FROM parts WHERE production_order_id=? ORDER BY id',(oid,)):
        label=f'部品 {no}（要求 {qty}個）'
        bulk=active_bulk_number(conn,pid)
        if bulk:
            from bulk_issue import issue_index
            issued=issue_index(conn).get(pid,0)
            if type(qty) is not int or qty<=0 or issued<qty:
                result.append(IssueItem('part',pid,oid,label,f'出庫 {issued}/{qty}個','まとめ手配の引当・出庫数量が不足しています。'))
        rows=conn.execute('SELECT id,route_id,status FROM procurements WHERE part_id=? ORDER BY route_id,process_order,id',(pid,)).fetchall()
        finals={r[1]:(r[0],r[2]) for r in rows if not bulk or r[1]!=0}
        if not bulk and 0 not in finals:
            result.append(IssueItem('part',pid,oid,label,'手配なし','通常手配がありません。'))
        delivered=0
        all_known=not bulk and bool(finals) and 0 in finals
        for route,(proc,status) in finals.items():
            title=label+('／通常' if not route else f'／補充ID:{route}')
            linked=conn.execute('SELECT 1 FROM mes_work_order_sources WHERE part_id=? AND route_id=? UNION SELECT 1 FROM mes_work_order_operation_sources WHERE procurement_id=?',(pid,route,proc)).fetchone()
            error=''
            if linked:
                try:
                    _,_,wid,_=linked_operation(conn,proc)
                    if procurement_quantities(conn,proc) is None:
                        raise ValueError('全数指示との関連を確認してください。')
                    delivered += delivery_summary(conn,wid)['delivered']
                    if status!='出庫済':
                        validate_stage(conn,proc,'出庫済',expected=status)
                except ValueError as exc:
                    error=str(exc); all_known=False
            else:
                all_known=False
                # Historical receipt is a legitimate status fact, not a quantity.
                if canonical_stage(status) not in STAGES:
                    error='納入実績または製作指示の連携を確認してください。'
            if status!='出庫済' or error:
                result.append(IssueItem('proc',proc,oid,title,status or '未手配',error))
        if all_known and delivered < qty:
            result.append(IssueItem('part',pid,oid,label,f'納品 {delivered}個','確認済み納品数量が要求数量に不足しています。'))
    return result

def required_sub_sources(conn, order_id, masters=None, plans=None, records=None):
    """Confirmed destinations take precedence over master-derived candidates."""
    if masters is None or plans is None:
        masters,plans=_plans(conn,order_id)
    if records is None:
        records=supply_records(conn)
    selected=next(p for p in plans if p[0]==order_id)
    master=masters.get(selected[3])
    sources={p[0]:p for p in plans if p[0] in records and records[p[0]][0]==order_id}
    missing=[]
    if master is not None and master[1]=='Assy':
        for m in masters.values():
            if m[1]!='Sub Assy' or m[2]!=master[0]: continue
            matches=[p for p in plans if p[3]==m[0]]
            if len(matches)!=1:
                missing.append(IssueItem('missing',m[0],order_id,f'Sub Assy {m[3]}','供給工程未確定','同じ製番の供給元を一意に特定できません。'))
                continue
            p=matches[0]
            if p[0] not in records: sources[p[0]]=p
    return sources,missing


def completion_items(conn, order_id):
    """Preview under the same transaction as commit; no writes."""
    if not available(conn): return ()
    masters,plans=_plans(conn,order_id)
    records=supply_records(conn)
    sources, result=required_sub_sources(conn,order_id,masters,plans,records)
    for sid,p in sorted(sources.items()):
        saved=records.get(sid)
        stage=saved[1] if saved else '納入前'
        label=f'Sub Assy {p[1]} {masters.get(p[3],(None,None,None,""))[3]}'
        if stage=='出庫済' and p[2]=='完了': continue
        error=''
        try:
            if not saved and resolve_supply_target(conn,sid)!=order_id: raise ValueError('供給先が一致しません。')
        except ValueError as exc: error=str(exc)
        # Previously completed Sub Assy may predate the supply guard.
        result.extend(_part_items(conn,sid))
        result.append(IssueItem('sub',sid,order_id,label,stage+('／組立未完了' if p[2]!='完了' else ''),error))
    result.extend(_part_items(conn,order_id))
    return tuple(result)

def preview_completion(conn, order_id):
    if conn.in_transaction: raise ValueError('別の更新処理が進行中です。')
    conn.execute('BEGIN')
    try: return completion_items(conn,order_id)
    finally: conn.rollback()

def _mark(conn, order_id, item, old, new):
    conn.execute('INSERT INTO assembly_deemed_issue_history(assembly_order_id,kind,supply_id,old_state,new_state,reported_at) VALUES(?,?,?,?,?,?)',
                 (order_id,item.kind,item.id,old,new,datetime.now().isoformat(timespec='seconds')))

def apply_completion(conn, order_id, approved):
    items=completion_items(conn,order_id)
    if any(i.error for i in items):
        raise ValueError('出庫確認できない対象があります。\n'+'\n'.join(f'{i.label}：{i.error}' for i in items if i.error))
    if items and approved != items:
        raise ValueError('未出庫の供給品があります。見なし出庫の確認が必要です。')
    if approved is not None and approved != items:
        raise ValueError('供給状況が変更されました。再確認してください。')
    for item in items:
        if item.kind=='proc':
            row=conn.execute('SELECT * FROM procurements WHERE id=?',(item.id,)).fetchone()
            if conn.execute('SELECT 1 FROM mes_work_order_sources WHERE part_id=? AND route_id=? UNION SELECT 1 FROM mes_work_order_operation_sources WHERE procurement_id=?',(row['part_id'],row['route_id'],item.id)).fetchone():
                set_stage(conn,item.id,'出庫済',expected=item.status)
            else:
                if row['is_additional']: check_progress_preserved({'status':'出庫済'},row)
                else: check_individual_progress(conn,{'status':'出庫済'},row)
                conn.execute("UPDATE procurements SET status='出庫済',updated_at=? WHERE id=?",(datetime.now().isoformat(timespec='seconds'),item.id))
            _mark(conn,order_id,item,item.status,'出庫済')
        elif item.kind=='sub':
            old=conn.execute('SELECT state FROM production_orders WHERE id=?',(item.id,)).fetchone()[0]
            if old!='完了':
                conn.execute("UPDATE production_orders SET state='完了',updated_at=? WHERE id=?",(datetime.now().isoformat(timespec='seconds'),item.id))
                _mark(conn,order_id,item,old,'完了')
            saved=supply_records(conn).get(item.id)
            stage=saved[1] if saved else '納入前'
            write_supply_stage(conn,item.id,stage,'出庫済',expected_target=item.target)
            _mark(conn,order_id,item,stage,'出庫済')


def deemed_procurement_history(conn,pid):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='assembly_deemed_issue_history'").fetchone(): return ''
    rows=conn.execute("SELECT assembly_order_id,old_state,reported_at FROM assembly_deemed_issue_history WHERE kind='proc' AND supply_id=? ORDER BY id",(pid,)).fetchall()
    return '\n'.join(f'見なし出庫履歴：組立ID {r[0]}／{r[1]} → 出庫済／報告 {r[2]}' for r in rows)
