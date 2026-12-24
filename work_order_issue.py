"""Atomic issue from an explicit supply source; no UI or allocation side effects."""
from datetime import date, datetime
from work_order_sources import SourceKey, SourceError, read_source, link_work_order
from procurement_types import owner_kind
from issue_recovery import step_issues, schedule_issues
from vendor_classification import resolve_vendor_name



def suggest_work_order_number(conn):
    """Same format as batch issue; availability is checked but not reserved."""
    from uuid import uuid4
    for _ in range(32):
        candidate='WO-'+uuid4().hex[:12].upper()
        if not conn.execute('SELECT 1 FROM mes_work_orders WHERE work_order_no=?',(candidate,)).fetchone():
            return candidate
    raise SourceError('製作指示番号の候補を作成できません。もう一度お試しください。')


def ensure_issue_schema(conn):
    with conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS mes_work_order_operation_sources (
            operation_id INTEGER PRIMARY KEY REFERENCES mes_work_order_operations(id) ON DELETE RESTRICT,
            procurement_id INTEGER REFERENCES procurements(id) ON DELETE RESTRICT,
            source_process_order INTEGER NOT NULL)''')


def _day(value):
    if value in (None, ''):
        return None
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except (ValueError, TypeError):
        pass
    raise SourceError('手配日程の形式が不正です。')


def _operations(conn, source):
    result = []
    if source['kind'] == 'bulk':
        start_day, due_day = _day(source.get('planned_start')), _day(source.get('planned_due'))
        if not start_day or not due_day or start_day > due_day:
            raise SourceError('まとめ手配の計画着手日・納品期限を確認してください。')
    for step in source['steps']:
        if isinstance(step, dict):
            seq, kind, name, vendor = (step[k] for k in ('process_order','procurement_type','processing_details','vendor'))
            pid = step['id']
            start, finish = step.get('planned_start_date'), step.get('due_date')
        else:
            seq, kind, name, vendor = step[:4]
            pid, start, finish = None, None, None
        name, vendor = ((v or '').strip() for v in (name,vendor))
        problems = step_issues(kind, name, vendor, conn=conn)
        if isinstance(step, dict): problems.extend(schedule_issues(step))
        if problems:
            raise SourceError(f'{seq}工程：' + '、'.join(problems))
        start, finish = _day(start), _day(finish)
        owner, who = owner_kind(kind), resolve_vendor_name(conn, vendor)
        # 購入の区分は保持し、内容が空欄の場合だけ従来の名前を補う。
        if kind == '部品購入' and not name:
            name = '部品購入'
        if type(seq) is not int or seq < 0 or not name or (start and finish and start > finish):
            raise SourceError(f'{seq}工程：工程内容または日程が不正です。')
        result.append((seq,name,owner,who,start,finish,pid))
    if not result or len({r[0] for r in result}) != len(result):
        raise SourceError('手配工程が空、または工程順が重複しています。')
    return result


def issued_quantity(conn, key):
    if key.kind.startswith('individual'):
        predicate, args = 's.part_id=? AND s.route_id=?', (key.source_id,key.route_id)
    elif key.kind == 'bulk':
        predicate, args = 's.bulk_order_id=? AND s.bulk_addition_id IS NULL', (key.source_id,)
    else:
        predicate, args = 's.bulk_addition_id=?', (key.source_id,)
    return conn.execute('SELECT COALESCE(SUM(w.planned_quantity),0) FROM mes_work_orders w JOIN mes_work_order_sources s ON s.work_order_id=w.id WHERE s.kind=? AND '+predicate,(key.kind,*args)).fetchone()[0]


PARTIALLY_ISSUED = '一部発行済み（追加発行不可。既存指示を確認してください）'

def validate_single_issue(total, issued, quantity):
    if issued > 0:
        raise SourceError(PARTIALLY_ISSUED)
    if quantity != total:
        raise SourceError('分割発行はできません。手配数量の全数を指示してください。')


FULLY_ISSUED = '全数発行済み（再発行不要）'


def issue_status(source, remaining, error):
    if error:
        return error
    if source and 0 < remaining < source['quantity']:
        return PARTIALLY_ISSUED
    return '発行可能'


def _issue_in_transaction(conn, key, expected, order_no, quantity, notes):
    if not isinstance(order_no,str) or not order_no.strip() or not isinstance(notes,str):
        raise SourceError('製作指示番号・備考を確認してください。')
    if type(quantity) is not int or quantity <= 0:
        raise SourceError('指示数量は正の整数で指定してください。')
    source = read_source(conn,key)
    if source != expected:
        raise SourceError('手配内容が変更されました。再確認してください。')
    remaining = source['quantity'] - issued_quantity(conn,key)
    if source['quantity'] > 0 and remaining == 0:
        raise SourceError(FULLY_ISSUED)
    if quantity > remaining:
        raise SourceError('未指示数量を超えています。')
    validate_single_issue(source['quantity'], source['quantity'] - remaining, quantity)
    ops = _operations(conn, source)
    required = _day(source.get('parts_completion_date') if key.kind.startswith('individual') else source.get('planned_due') if key.kind == 'bulk' else None)
    oid = conn.execute('''INSERT INTO mes_work_orders(work_order_no,part_no,planned_quantity,required_date,route_code,notes,created_at)
        VALUES(?,?,?,?,?,?,?)''',(order_no.strip(),source['part_no'],quantity,required,'手配連携',notes.strip(),datetime.now().isoformat(timespec='seconds'))).lastrowid
    link_work_order(conn,oid,key,expected)
    for seq,name,owner,who,start,finish,pid in ops:
        opid=conn.execute('''INSERT INTO mes_work_order_operations(work_order_id,process_order,process_name,owner_kind,owner_name,planned_start_date,planned_finish_date)
            VALUES(?,?,?,?,?,?,?)''',(oid,seq,name,owner,who,start,finish)).lastrowid
        conn.execute('INSERT INTO mes_work_order_operation_sources(operation_id,procurement_id,source_process_order) VALUES(?,?,?)',(opid,pid,seq))
    return oid

def issue_from_supply(conn, key, expected, order_no, quantity, notes=''):
    if conn.in_transaction:
        raise SourceError('別の更新処理が進行中です。')
    conn.execute('BEGIN IMMEDIATE')
    try:
        oid = _issue_in_transaction(conn,key,expected,order_no,quantity,notes)
        conn.commit()
        return oid
    except BaseException:
        conn.rollback()
        raise

def issue_batch(conn, entries):
    """All selected entries succeed or roll back together."""
    if conn.in_transaction:
        raise SourceError('別の更新処理が進行中です。')
    conn.execute('BEGIN IMMEDIATE')
    try:
        ids = [_issue_in_transaction(conn,*entry) for entry in entries]
        conn.commit()
        return ids
    except BaseException:
        conn.rollback()
        raise


def supply_choices(conn, selection):
    """Positive part or negative bulk selection, explicit routes only."""
    if type(selection) is not int or selection == 0:
        raise SourceError('手配対象を選択してください。')
    if selection > 0:
        keys = [SourceKey('individual', selection)]
        keys += [SourceKey('individual_additional', selection, r[0]) for r in conn.execute(
            'SELECT DISTINCT route_id FROM procurements WHERE part_id=? AND is_additional=1 ORDER BY route_id', (selection,))]
    else:
        keys = [SourceKey('bulk', -selection)]
        keys += [SourceKey('bulk_additional', r[0]) for r in conn.execute(
            'SELECT id FROM bulk_procurement_additions WHERE bulk_order_id=? ORDER BY id', (-selection,))]
    result = []
    for key in keys:
        try:
            source = read_source(conn,key)
        except SourceError as exc:
            result.append((key,None,0,[],str(exc)))
            continue
        remaining = source['quantity'] - issued_quantity(conn,key)
        try:
            ops = _operations(conn, source)
            error = '' if remaining > 0 else '未指示数量がありません。'
        except SourceError as exc:
            ops, error = [], str(exc)
        if source['quantity'] > 0 and remaining == 0:
            error = FULLY_ISSUED
        elif remaining < 0:
            error = '指示済数量が手配数量を超過しています。'
        elif remaining < source['quantity']:
            error = PARTIALLY_ISSUED
        result.append((key,source,remaining,ops,error))
    return result


def guard_archive_scope(conn, scope):
    if scope in ('orders','parts','procurements') and conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='assembly_deemed_issue_history'").fetchone():
        query="SELECT 1 FROM assembly_deemed_issue_history"+("" if scope=='orders' else " WHERE kind='proc'")+" LIMIT 1"
        if conn.execute(query).fetchone():
            raise SourceError('組立の見なし出庫履歴があります。関連範囲の一括置換・クリアは未対応です。')
    if scope in ('orders','parts','procurements') and conn.execute('SELECT 1 FROM mes_work_order_sources LIMIT 1').fetchone():
        raise SourceError('手配連携済みの製作指示があります。完全復元対応まで、この範囲のアーカイブ・クリア・復帰はできません。')
