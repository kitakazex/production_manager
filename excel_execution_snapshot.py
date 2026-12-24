"""Read-only Excel projection of bulk supply, allocation and assembly actuals."""
from collections import defaultdict
import pandas as pd
from assembly_master_store import format_assembly_master_id
from assembly_attention import assembly_warning, pending_parts, pending_sub_assys
from assembly_supply_actuals import supply_records
from bulk_progress_view import bulk_progress_view
from bulk_execution_view import bulk_execution_index, bulk_execution_text
from bulk_allocation import allocation_index, allocation_snapshot
from bulk_issue import issue_index
from work_order_deliveries import delivery_summary
from progress_logistics import PERCENT
from progress_procurement_route import route_progress_text, started_procurement_ids
from progress_completion import completed_procurement_ids
from common_progress_master import STATUS_PROGRESS

REFERENCE_HEADER = '参照専用（取込不可）'


def _dicts(conn, sql, args=()):
    cur = conn.execute(sql, args)
    keys = [c[0] for c in cur.description]
    return [dict(zip(keys, row)) for row in cur]


def _frame(headers, rows):
    result = pd.DataFrame.from_records(rows, columns=headers)
    result[REFERENCE_HEADER] = '参照専用'
    return result


def bulk_frames(conn, orders, issues):
    plans, work, demands = [], [], []
    for order in orders:
        bid, number, part = order['id'], order['number'], order['part']
        _, sources, targets = allocation_snapshot(conn, bid)
        by_work = {r[0]: r for r in sources}
        groups = defaultdict(list)
        for wid, no, qty, needed, addition in conn.execute("""
            SELECT w.id,w.work_order_no,w.planned_quantity,w.required_date,s.bulk_addition_id
            FROM mes_work_order_sources s JOIN mes_work_orders w ON w.id=s.work_order_id
            WHERE s.bulk_order_id=? AND s.kind IN ('bulk','bulk_additional') ORDER BY w.id
        """, (bid,)):
            facts = delivery_summary(conn, wid)
            ops = conn.execute('SELECT work_state,completed_on FROM mes_work_order_operations WHERE work_order_id=?',(wid,)).fetchall()
            count = sum(r[0]=='完了' and bool(r[1]) for r in ops)
            allocated = by_work[wid][4] if addition is None else None
            work.append((number, '通常' if addition is None else '追加', addition, part, no, qty, needed,
                         count, len(ops), facts['final_good'], facts['defective_events'], facts['delivered'],
                         facts['remaining'], facts['status'], allocated,
                         facts['delivered']-allocated if allocated is not None else None))
            groups[addition].append((qty, facts['delivered']))
        duration, draft, created = conn.execute(
            'SELECT duration,draft_name,created_at FROM bulk_procurement_orders WHERE id=?',(bid,)).fetchone()
        entries = [(None, order['quantity'], order['start'], order['due'], duration, draft, created, '', '', '', '')]
        entries.extend((a['id'],a['quantity'],None,None,None,'',a['created_at'],a['reason'],a['proposer'],a['approver'],a['remarks']) for a in order['additions'])
        for aid, qty, start, due, days, draft_name, created_at, reason, proposer, approver, notes in entries:
            instructed = sum(x[0] for x in groups[aid])
            delivered = sum(x[1] for x in groups[aid])
            allocated = sum(r[4] for r in sources) if aid is None else None
            issued = sum(issues.get(r[0],0) for r in targets) if aid is None else None
            plans.append((number,'通常' if aid is None else '追加',aid,part,order['name'],qty,start,due,days,draft_name,created_at,
                          instructed,max(0,qty-instructed),delivered,allocated,
                          delivered-allocated if allocated is not None else None,issued,
                          '対象' if aid is None else '追加手配の引当・出庫は未対応',
                          f'指示数量超過 {instructed-qty}個' if instructed>qty else '',reason,proposer,approver,notes))
        due_by_id = {d['part_id']:d['due'] for d in order['demands']}
        for pid, prod, assembly, qty, current, allocated in targets:
            issued = issues.get(pid,0)
            demands.append((number,prod,assembly,part,pid,qty,current,due_by_id[pid],
                            allocated,qty-allocated,issued,allocated-issued,current-issued,
                            '' if qty==current else '登録時と現在の要求数量不一致'))
    allocations = conn.execute("""
        SELECT b.order_no,a.id,w.work_order_no,p.part_no,d.production_no,d.assembly_process,a.quantity,
          COALESCE((SELECT SUM(i.quantity) FROM bulk_allocation_issues i
             WHERE i.allocation_id=a.id AND i.cancelled_at IS NULL),0),
          a.created_at,CASE WHEN a.cancelled_at IS NULL THEN '有効' ELSE '取消済' END,
          a.cancelled_at,a.cancel_reason
        FROM bulk_allocations a JOIN bulk_procurement_orders b ON b.id=a.bulk_order_id
        JOIN mes_work_orders w ON w.id=a.work_order_id JOIN parts p ON p.id=a.part_id
        JOIN bulk_procurement_demands d ON d.bulk_order_id=a.bulk_order_id AND d.part_id=a.part_id
        ORDER BY b.order_no,a.id
    """).fetchall()
    shipments = conn.execute("""
        SELECT b.order_no,i.id,a.id,w.work_order_no,p.part_no,d.production_no,d.assembly_process,
          i.issued_on,i.quantity,i.created_at,
          CASE WHEN i.cancelled_at IS NULL AND a.cancelled_at IS NULL THEN '有効' ELSE '取消済' END,
          i.cancelled_at,i.cancel_reason
        FROM bulk_allocation_issues i JOIN bulk_allocations a ON a.id=i.allocation_id
        JOIN bulk_procurement_orders b ON b.id=a.bulk_order_id
        JOIN mes_work_orders w ON w.id=a.work_order_id JOIN parts p ON p.id=a.part_id
        JOIN bulk_procurement_demands d ON d.bulk_order_id=a.bulk_order_id AND d.part_id=a.part_id
        ORDER BY b.order_no,i.id
    """).fetchall()
    return {
        'まとめ手配': _frame(('まとめ製番','手配種別','追加経路ID','品番','品名','手配数量','計画着手','納品期限','必要日数','検討案名（参考）','登録日時',
                           '指示済数量','未指示数量','納品累計','引当済数量','未引当納品数量','出庫済数量','引当・出庫管理','判定',
                           '追加理由','起案者','承認者','備考'),plans),
        'まとめ手配製作指示': _frame(('まとめ製番','手配種別','追加経路ID','品番','製作指示番号','指示数量','必要日',
                             '完了工程数','工程数','最終工程良品数量','不良累計','納品累計','未納数量','納品状態','引当済数量','未引当納品数量'),work),
        'まとめ手配要求元': _frame(('まとめ製番','要求元製番','組立工程ID','品番','部品ID','登録時数量','現在要求数量','登録時納品期限',
                            '引当済数量','未引当要求数量','出庫済数量','引当済未出庫数量','要求未出庫数量','判定'),demands),
        '引当履歴': _frame(('まとめ製番','引当ID','供給元製作指示','品番','要求元製番','組立工程ID','引当数量','出庫済','登録日時','状態','取消日時','取消理由'),[tuple(r) for r in allocations]),
        '出庫履歴': _frame(('まとめ製番','出庫ID','引当ID','供給元製作指示','品番','要求元製番','組立工程ID','出庫日','出庫数量','登録日時','状態','取消日時','取消理由'),[tuple(r) for r in shipments]),
    }


def assembly_frames(conn, covered, issues, today, status_progress=STATUS_PROGRESS):
    orders = _dicts(conn, 'SELECT * FROM production_orders')
    masters = {m['id']:m for m in _dicts(conn,'SELECT id,series,process_order,process_name,assembly_kind,supply_to_master_id FROM assembly_process_masters')}
    links = {r[0]:r[1] for r in conn.execute('SELECT production_order_id,master_id FROM assembly_plan_master_links')}
    codes = {(m['series'],format_assembly_master_id(m['id'])):m['id'] for m in masters.values()}
    def master(r):
        return masters.get(links.get(r['id'],codes.get((r['series'],r['assembly_process']))),{})
    def name(r):
        return master(r).get('process_name') or r['assembly_process'] or '（未展開）'
    def seq(r):
        return master(r).get('process_order')
    orders.sort(key=lambda r:(r['production_no'],seq(r) is None,seq(r) or 0,r['id']))
    by_id = {r['id']:r for r in orders}
    tree = _dicts(conn, """SELECT po.id AS order_id, pt.id AS part_id, pt.part_no, pt.part_name, pt.quantity,
        pr.id AS procurement_id,pr.route_id,pr.process_order,pr.status AS procurement_status
        FROM production_orders po LEFT JOIN parts pt ON pt.production_order_id=po.id
        LEFT JOIN procurements pr ON pr.part_id=pt.id
        ORDER BY po.id,pt.part_no,pr.route_id,pr.process_order,pr.id""")
    pending = pending_parts(tree,covered,issues)
    visible = pending_parts(tree,covered,issues,include_issued=True)
    subs = pending_sub_assys(conn,orders)
    supplies = supply_records(conn)
    execution = bulk_execution_index(conn)
    allocations = allocation_index(conn)
    completed, started = completed_procurement_ids(conn), started_procurement_ids(conn)
    routes = defaultdict(list)
    for r in _dicts(conn,'SELECT * FROM procurements ORDER BY part_id,route_id,process_order,id'):
        routes[r['part_id']].append(r)
    deemed = set()
    histories = []
    for hid, oid, kind, sid, old, new, reported in conn.execute("""
        SELECT id,assembly_order_id,kind,supply_id,old_state,new_state,reported_at
        FROM assembly_deemed_issue_history ORDER BY id"""):
        deemed.add(oid)
        if kind=='sub':
            deemed.add(sid)
        target = by_id.get(oid,{})
        source = by_id.get(sid,{}) if kind=='sub' else {}
        histories.append((hid,oid,target.get('production_no'),target.get('assembly_process'),
                          'Sub Assy' if kind=='sub' else '部品手配' if kind=='proc' else kind,
                          sid,source.get('production_no'),source.get('assembly_process'),old,new,reported))
    actuals, checks = [], []
    for r in orders:
        oid=r['id']
        m=master(r)
        kind=m.get('assembly_kind')
        destination=masters.get(m.get('supply_to_master_id'))
        target_label=f"{format_assembly_master_id(destination['id'])} / {destination['process_name']}" if destination else ('未設定' if kind=='Sub Assy' else '—')
        saved=supplies.get(oid)
        confirmed=by_id.get(saved[0]) if saved else None
        warn=assembly_warning(r,len(pending.get(oid,())),today,len(subs.get(oid,())))
        if oid in deemed:
            warn += ('／' if warn else '')+'見なし履歴あり'
        actuals.append((r['production_no'],seq(r),r['series'],r['assembly_process'],name(r),kind or '未設定',target_label,
                        r['parts_completion_date'],r['assembly_start_date'],r['assembly_finish_date'],r['state'],warn,
                        f"{confirmed['production_no']} / {confirmed['assembly_process']} / {name(confirmed)}" if confirmed else '—',
                        f"{saved[1]} ({PERCENT.get(saved[1],0)}%)" if saved else ('納入前' if kind=='Sub Assy' else '—'),
                        len(pending.get(oid,())),len(subs.get(oid,()))))
        for part in visible.get(oid,()):
            pid=part['part_id']
            supply=covered.get(pid)
            text=route_progress_text(routes[pid],completed,status_progress,started,covered=bool(supply))
            if supply:
                text=bulk_execution_text(supply['number'],supply['quantity'],execution.get(supply['id'],[]))
                text+=f"／この製番の引当 {allocations.get(pid,0)}/{part['quantity']}個／出庫 {issues.get(pid,0)}/{part['quantity']}個"
            checks.append((r['production_no'],r['assembly_process'],name(r),'部品',part['part_no'],part['part_name'],part['quantity'],
                           '／'.join(f'{label}：{status}' for label,status in part['checks']),text,supply['number'] if supply else '',
                           allocations.get(pid,0) if supply else None,issues.get(pid,0) if supply else None))
        for sub in subs.get(oid,()):
            checks.append((r['production_no'],r['assembly_process'],name(r),'Sub Assy',sub['code'],sub['name'],None,
                           sub['reason'],f"{sub['state']} ／ {sub['stage']}",'',None,None))
    return {
        '組立実績':_frame(('製番','工程順','機種','組立工程ID','組立工程名','組立区分（マスタ）','供給先Assy（マスタ）',
                       '部品集結予定','組立開始予定','組立完了予定','状態','判定','確定供給先','Sub Assy物流状態','要確認部品数','要確認Sub Assy数'),actuals),
        '組立供給品確認':_frame(('製番','組立工程ID','組立工程名','供給品区分','品番／組立工程ID','品名／工程名','要求数量',
                           '未納・要確認経路','進捗と状態','まとめ製番','引当済数量','出庫済数量'),checks),
        '組立見なし履歴':_frame(('履歴ID','組立計画ID','製番','組立工程ID','供給品区分','供給元ID','供給元製番','供給元組立工程ID',
                           '変更前状態','変更後状態','報告日時（実績日ではない）'),histories),
    }


def execution_frames(conn, today, status_progress=STATUS_PROGRESS):
    orders, covered = bulk_progress_view(conn)
    issues = issue_index(conn)
    return {**bulk_frames(conn,orders,issues), **assembly_frames(conn,covered,issues,today,status_progress)}
