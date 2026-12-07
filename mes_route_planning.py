"""MES工程ルートの明示的な展開。従来の手配工程を変更しない。"""
from datetime import date, timedelta


class MesRoutePlanningError(ValueError):
    pass


def ensure_plan_columns(conn):
    """既存の工程実績を維持したまま任意の予定日列を追加する。"""
    cols = {r[1] for r in conn.execute('PRAGMA table_info(mes_work_order_operations)')}
    if not cols:
        raise MesRoutePlanningError('MES工程テーブルが見つかりません')
    with conn:
        for name in ('planned_start_date', 'planned_finish_date'):
            if name not in cols:
                conn.execute(f'ALTER TABLE mes_work_order_operations ADD COLUMN {name} TEXT')


def list_matching_masters(conn, part_no):
    return conn.execute('''SELECT id, part_no, route_name FROM route_masters
        WHERE part_no=? ORDER BY route_name, id''', (part_no,)).fetchall()


def _convert_route_step(step):
    """手配用マスタは担当区分がないため、曖昧な行を無断変換しない。"""
    order, kind, name, vendor, lt = step
    kind = (kind or '').strip()
    vendor = (vendor or '').strip()
    name = (name or '').strip()
    if not name:
        raise MesRoutePlanningError(f'{order}工程：加工内容が空欄です')
    if type(lt) is not int or lt < 1:
        raise MesRoutePlanningError(f'{order}工程：標準LTは1以上の日数にしてください')
    if kind in ('社内加工', '組立') and not vendor:
        return (order, name, '社内', '社内担当（要確認）', lt)
    if kind in ('加工', '外注加工') and vendor:
        return (order, name, '社外', vendor, lt)
    raise MesRoutePlanningError(
        f'{order}工程：手配区分「{kind}」／発注先「{vendor}」をMES工程へ安全に変換できません。'
        '社内加工・組立（発注先空欄）または加工・外注加工（発注先あり）を指定してください')


def preview_route(conn, work_order_id, master_id):
    order = conn.execute('SELECT part_no,required_date FROM mes_work_orders WHERE id=?',
                         (work_order_id,)).fetchone()
    master = conn.execute('SELECT part_no,route_name FROM route_masters WHERE id=?',
                          (master_id,)).fetchone()
    if not order or not master:
        raise MesRoutePlanningError('製作指示または工程マスタがありません')
    if order[0] != master[0]:
        raise MesRoutePlanningError('品番が一致しない工程マスタは展開できません')
    steps = conn.execute('''SELECT process_order,procurement_type,processing_details,vendor,lead_time_days
                            FROM route_master_steps WHERE route_master_id=? ORDER BY process_order''',
                         (master_id,)).fetchall()
    if not steps:
        raise MesRoutePlanningError('工程マスタに工程が登録されていません')
    converted = [_convert_route_step(tuple(s)) for s in steps]
    required = order[1]
    if not required:
        raise MesRoutePlanningError('必要日が未設定です。予定日を計算できません')
    try:
        finish = date.fromisoformat(required)
    except ValueError:
        raise MesRoutePlanningError('必要日がYYYY-MM-DD形式ではありません') from None
    result = []
    # 簡易逆算：暦日、着手日・完成日を含む、工程間の余裕・設備負荷は未考慮
    for seq, name, owner_kind, owner_name, days in reversed(converted):
        start = finish - timedelta(days=days - 1)
        result.append((seq, name, owner_kind, owner_name, days,
                       start.isoformat(), finish.isoformat()))
        finish = start - timedelta(days=1)
    result.reverse()
    return result


def expand_route(conn, work_order_id, master_id):
    """未展開の指示だけをトランザクションで生成する。再実行は拒否。"""
    with conn:
        exists = conn.execute('SELECT 1 FROM mes_work_order_operations WHERE work_order_id=? LIMIT 1',
                              (work_order_id,)).fetchone()
        if exists:
            raise MesRoutePlanningError('既に工程が登録されています。二重展開を防ぐため実行できません')
        plan = preview_route(conn, work_order_id, master_id)
        for seq, name, owner_kind, owner_name, _days, start, finish in plan:
            conn.execute('''INSERT INTO mes_work_order_operations
                (work_order_id,process_order,process_name,owner_kind,owner_name,
                 planned_start_date,planned_finish_date)
                 VALUES (?,?,?,?,?,?,?)''',
                 (work_order_id,seq,name,owner_kind,owner_name,start,finish))
        conn.execute('UPDATE mes_work_orders SET route_code=? WHERE id=?',
                     (f'RM-{master_id}',work_order_id))
    return plan
