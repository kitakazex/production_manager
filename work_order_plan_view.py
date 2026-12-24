"""Current planning dates for explicitly linked individual operations.

Keep issue-time recorded plans intact. Unlinked and bulk operations have
no corresponding per-step procurement record and retain their own dates.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class OperationDates:
    start: str | None
    finish: str | None
    recorded_start: str | None
    recorded_finish: str | None
    linked: bool

    def tooltip(self):
        if not self.linked:
            return '製作指示に保存された予定日です。'
        return ('現在の手配工程の着手予定日・計画納期を参照しています。'
                '\n発行時の保存日程：'
                f'{self.recorded_start or "未設定"} ～ {self.recorded_finish or "未設定"}')


def operation_dates(conn, operation_id):
    row = conn.execute('''SELECT o.planned_start_date,o.planned_finish_date,
        p.id,p.planned_start_date,p.due_date
        FROM mes_work_order_operations o
        LEFT JOIN mes_work_order_sources s ON s.work_order_id=o.work_order_id
        LEFT JOIN mes_work_order_operation_sources l ON l.operation_id=o.id
        LEFT JOIN procurements p ON p.id=l.procurement_id
          AND p.part_id=s.part_id AND p.route_id=s.route_id
          AND p.process_order=l.source_process_order
          AND l.source_process_order=o.process_order
          AND ((s.kind='individual' AND p.is_additional=0)
            OR (s.kind='individual_additional' AND p.is_additional=1))
        WHERE o.id=?''', (operation_id,)).fetchone()
    if row is None:
        raise ValueError('対象の製作指示工程がありません。')
    recorded_start, recorded_finish, pid, start, finish = row
    if pid is None:
        return OperationDates(recorded_start, recorded_finish, recorded_start, recorded_finish, False)
    return OperationDates(start, finish, recorded_start, recorded_finish, True)


def can_expand_independent_route(conn, order_id):
    """Only standalone, unexpanded work orders can use master expansion."""
    if order_id is None:
        return False
    return bool(conn.execute('''SELECT 1 FROM mes_work_orders w
        WHERE id=? AND NOT EXISTS (
            SELECT 1 FROM mes_work_order_sources s WHERE s.work_order_id=w.id)
        AND NOT EXISTS (
            SELECT 1 FROM mes_work_order_operations o WHERE o.work_order_id=w.id)''',
        (order_id,)).fetchone())
