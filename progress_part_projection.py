"""Shared part-level engineering progress, not material fulfilment."""
from dataclasses import dataclass
from progress_completion import projected_progress

@dataclass(frozen=True)
class PartProgress:
    percent: int | None
    status: str


def part_progress(rows, completed_ids, status_progress, *, covered=False):
    if covered:
        return PartProgress(None, 'まとめ手配・引当未連携')
    rows = list(rows)
    if any(r['is_additional'] for r in rows):
        return PartProgress(None, '追加手配あり・工程別参照')
    if not rows:
        return PartProgress(0, '工程未展開')
    values = [projected_progress(status_progress.get(r['status'] or '未手配', 0),
                                 r['id'] in completed_ids) for r in rows]
    percent = round(sum(values) / len(values))
    if all(v == 100 for v in values):
        status = '全工程進捗100%'
    elif all(r['status'] in ('未手配', '', None) and r['id'] not in completed_ids for r in rows):
        status = '全工程未手配'
    else:
        status = '工程進行中'
    return PartProgress(percent, status)


def part_progress_index(rows, completed_ids, status_progress, covered):
    grouped = {}
    for row in rows:
        grouped.setdefault(row['part_id'], []).append(row)
    return {pid: part_progress(group, completed_ids, status_progress, covered=pid in covered)
            for pid, group in grouped.items()}
