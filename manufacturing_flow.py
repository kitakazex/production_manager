"""加工・組立の工程状態管理。procurements（手配・供給）とは独立。"""
from datetime import date

STATES = ('未着手', '着手中', 'トラブル／停止中', '完了')
OWNERS = ('社内', '社外')
MILESTONES = ('納品', '検査合格', '入庫', '出庫準備', '出庫')


class FlowError(ValueError):
    pass


def _day(value):
    try:
        if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except (TypeError, ValueError):
        raise FlowError('実績日はYYYY-MM-DD形式で指定してください') from None


def create_tables(conn):
    """旧第1段階の表を破壊せず、工程状態・担当区分を追加。"""
    conn.execute('''CREATE TABLE IF NOT EXISTS manufacturing_steps (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        part_id INTEGER NOT NULL REFERENCES parts(id) ON DELETE CASCADE,
        process_order INTEGER NOT NULL,
        process_name TEXT NOT NULL,
        progress_percent INTEGER NOT NULL DEFAULT 0 CHECK(progress_percent BETWEEN 0 AND 100),
        completed_on TEXT,
        UNIQUE(part_id, process_order),
        CHECK ((progress_percent = 100 AND completed_on IS NOT NULL) OR
               (progress_percent < 100 AND completed_on IS NULL)))''')
    conn.execute('''CREATE TABLE IF NOT EXISTS part_flow_milestones (
        part_id INTEGER NOT NULL REFERENCES parts(id) ON DELETE CASCADE,
        milestone TEXT NOT NULL CHECK (milestone IN ('納品','検査合格','入庫','出庫準備','出庫')),
        completed_on TEXT NOT NULL,
        PRIMARY KEY (part_id, milestone))''')
    cols = {r[1] for r in conn.execute('PRAGMA table_info(manufacturing_steps)')}
    if 'work_state' not in cols:
        conn.execute("ALTER TABLE manufacturing_steps ADD COLUMN work_state TEXT NOT NULL DEFAULT '未着手'")
        conn.execute("UPDATE manufacturing_steps SET work_state=CASE WHEN progress_percent=100 THEN '完了' WHEN progress_percent>0 THEN '着手中' ELSE '未着手' END")
    if 'owner_kind' not in cols:
        conn.execute('ALTER TABLE manufacturing_steps ADD COLUMN owner_kind TEXT')
    if 'owner_name' not in cols:
        conn.execute("ALTER TABLE manufacturing_steps ADD COLUMN owner_name TEXT NOT NULL DEFAULT ''")
    # 旧工程の所属は推測しない。社内／社外を明示設定するまでは進行できない。
    conn.commit()


def _steps(conn, part_id):
    return conn.execute('''SELECT id, process_order, process_name, work_state, owner_kind,
                                 owner_name, completed_on FROM manufacturing_steps
                          WHERE part_id=? ORDER BY process_order, id''', (part_id,)).fetchall()


def list_steps(conn, part_id):
    return _steps(conn, part_id)


def _located(conn, step_id):
    row = conn.execute('SELECT part_id FROM manufacturing_steps WHERE id=?', (step_id,)).fetchone()
    if not row:
        raise FlowError('工程がありません')
    part_id = row[0]
    steps = _steps(conn, part_id)
    idx = next(i for i, s in enumerate(steps) if s[0] == step_id)
    return part_id, steps, idx


def add_step(conn, part_id, process_order, name, owner_kind, owner_name):
    if not conn.execute('SELECT 1 FROM parts WHERE id=?', (part_id,)).fetchone():
        raise FlowError('部品がありません')
    if type(process_order) is not int or process_order < 0 or not isinstance(name, str) or not name.strip():
        raise FlowError('工程情報が不正です')
    if owner_kind not in OWNERS or not isinstance(owner_name, str) or not owner_name.strip():
        raise FlowError('担当区分・担当部署／発注先を指定してください')
    if conn.execute('SELECT 1 FROM part_flow_milestones WHERE part_id=?', (part_id,)).fetchone():
        raise FlowError('検査・物流実績がある部品には工程を追加できません')
    if any(s[3] != '未着手' for s in _steps(conn, part_id)):
        raise FlowError('作業を開始した部品には工程を追加できません')
    try:
        with conn:
            return conn.execute('''INSERT INTO manufacturing_steps
                (part_id, process_order, process_name, owner_kind, owner_name)
                VALUES (?,?,?,?,?)''', (part_id, process_order, name.strip(), owner_kind, owner_name.strip())).lastrowid
    except Exception as exc:
        if 'UNIQUE constraint failed' in str(exc):
            raise FlowError('同じ工程順が既に登録されています') from None
        raise


def assign_owner(conn, step_id, owner_kind, owner_name):
    if owner_kind not in OWNERS or not isinstance(owner_name, str) or not owner_name.strip():
        raise FlowError('担当区分・担当部署／発注先を指定してください')
    part_id, steps, idx = _located(conn, step_id)
    current = steps[idx]
    has_followup = conn.execute('SELECT 1 FROM part_flow_milestones WHERE part_id=?', (part_id,)).fetchone()
    # 第1段階から移行した旧工程は所属不明。未設定に限って初回設定を許可する。
    if has_followup or (current[4] in OWNERS and any(s[3] != '未着手' for s in steps)):
        raise FlowError('作業開始後・後続実績登録後は担当区分を変更できません')
    with conn:
        conn.execute('UPDATE manufacturing_steps SET owner_kind=?, owner_name=? WHERE id=?',
                     (owner_kind, owner_name.strip(), step_id))


def can_start(conn, step_id):
    _, steps, idx = _located(conn, step_id)
    return (steps[idx][4] in OWNERS and bool(steps[idx][5].strip())
            and (idx == 0 or steps[idx-1][3] == '完了'))


def set_step_state(conn, step_id, state, completed_on=None, *, mode=None):
    if state not in STATES:
        raise FlowError('工程状態が不正です')
    if (state == '完了') != (completed_on is not None):
        raise FlowError('完了状態には完了日が必要です（その他の状態では指定しません）')
    if completed_on is not None:
        _day(completed_on)
    part_id, steps, idx = _located(conn, step_id)
    current = steps[idx]
    from progress_rollback_guard import is_rollback
    if is_rollback(current[3], state) and not getattr(mode, 'enabled', False):
        raise FlowError('ステータスの巻き戻しには管理者モードが必要です。')
    if current[4] not in OWNERS or not current[5].strip():
        raise FlowError('担当区分・担当部署／発注先を先に登録してください')
    if state != '未着手' and not can_start(conn, step_id):
        raise FlowError('先行工程が完了していないため着手できません')
    if state == '未着手' and current[3] != '未着手':
        # 誤入力の訂正は後続実績が無い場合に限る
        pass
    if idx > 0 and completed_on and (not steps[idx-1][6] or completed_on < steps[idx-1][6]):
        raise FlowError('先行工程より早い完了日は登録できません')
    if state != '完了' and any(s[3] != '未着手' for s in steps[idx+1:]):
        raise FlowError('後続工程に着手実績があるため完了を取り消せません')
    if completed_on and any(s[6] and completed_on > s[6] for s in steps[idx+1:]):
        raise FlowError('後続工程の完了日より遅い日付です')
    milestones = list(conn.execute('SELECT milestone, completed_on FROM part_flow_milestones WHERE part_id=?', (part_id,)))
    if idx == len(steps)-1 and milestones:
        if state != '完了':
            raise FlowError('検査・物流実績があるため最終工程の完了を取り消せません')
        if completed_on > min(r[1] for r in milestones):
            raise FlowError('後続実績より遅い完了日です')
    # 旧列は従来の制約との整合のためだけに維持する内部互換列。
    # 非完了を0、完了を100とし、加工進捗率として画面には表示しない。
    with conn:
        conn.execute('''UPDATE manufacturing_steps
                        SET work_state=?, progress_percent=?, completed_on=? WHERE id=?''',
                     (state, 100 if state == '完了' else 0, completed_on, step_id))


def next_milestone(conn, part_id):
    if not conn.execute('SELECT 1 FROM parts WHERE id=?', (part_id,)).fetchone():
        raise FlowError('部品がありません')
    steps = _steps(conn, part_id)
    if not steps or any(s[3] != '完了' for s in steps):
        return None
    if steps[-1][4] not in OWNERS:
        return None
    required = MILESTONES if steps[-1][4] == '社外' else MILESTONES[1:]
    done = {r[0] for r in conn.execute('SELECT milestone FROM part_flow_milestones WHERE part_id=?', (part_id,))}
    return next((m for m in required if m not in done), None)


def inspection_available(conn, part_id):
    return next_milestone(conn, part_id) == '検査合格'


def record_milestone(conn, part_id, milestone, completed_on):
    if milestone not in MILESTONES:
        raise FlowError('未定義の実績です')
    _day(completed_on)
    if next_milestone(conn, part_id) != milestone:
        raise FlowError('先行工程・納品・検査の完了条件を満たしていません')
    steps = _steps(conn, part_id)
    done = conn.execute('SELECT milestone,completed_on FROM part_flow_milestones WHERE part_id=?', (part_id,)).fetchall()
    prev = max([steps[-1][6]] + [r[1] for r in done])
    if completed_on < prev:
        raise FlowError('実績日が前段階より早いです')
    with conn:
        conn.execute('INSERT INTO part_flow_milestones(part_id,milestone,completed_on) VALUES (?,?,?)',
                     (part_id, milestone, completed_on))
