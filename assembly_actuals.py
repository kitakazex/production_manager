"""組立実績の状態は production_orders の同じ行を更新する。"""
from datetime import datetime

ASSEMBLY_STATES = ("計画", "進行中", "完了", "保留")


def update_assembly_state(conn, order_id, expected_state, state, *, mode=None, approved=None):
    """計画日程・部品実績を変更せず、選択した組立工程の状態を更新する。"""
    if state not in ASSEMBLY_STATES:
        raise ValueError("組立実績の状態が未定義です。")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT assembly_process, state FROM production_orders WHERE id=?", (order_id,)).fetchone()
        if row is None:
            raise ValueError("生産計画が見つかりません。")
        if not str(row[0] or "").strip():
            raise ValueError("組立工程を展開してから実績を登録してください。")
        if row[1] != expected_state:
            raise ValueError("状態が変更されています。一覧を再確認してください。")
        if state == expected_state:
            return False
        if expected_state == '完了' and not getattr(mode,'enabled',False):
            raise ValueError('組立完了の巻き戻しには管理者モードが必要です。')
        if state == '完了':
            from assembly_completion import apply_completion
            apply_completion(conn,order_id,approved)
        conn.execute("UPDATE production_orders SET state=?, updated_at=? WHERE id=?",
                     (state, datetime.now().isoformat(timespec="seconds"), order_id))
    return True
