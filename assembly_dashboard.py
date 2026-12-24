"""Read-only assembly projections for the dashboard; no inferred progress or writes."""
from collections import defaultdict
from dataclasses import dataclass
from assembly_attention import assembly_alerts
from assembly_actuals import ASSEMBLY_STATES


@dataclass(frozen=True)
class AssemblyRow:
    state: str
    expanded: bool
    finish: str
    alerts: tuple

    @property
    def warning(self):
        return '／'.join(label for label, _, _ in self.alerts)

    @property
    def late(self):
        return any(severe for _, _, severe in self.alerts)

    @property
    def earliest_due(self):
        return min((due for _, due, _ in self.alerts), default='')


@dataclass(frozen=True)
class CompletionCount:
    total: int
    completed: int
    unexpanded: int

    @property
    def percent(self):
        # Unknown plan scope cannot establish a full completion percentage.
        if not self.total or self.unexpanded:
            return None
        return self.completed * 100 // self.total

    @property
    def text(self):
        return f'{self.completed}/{self.total}' + (f'（未展開 {self.unexpanded}）' if self.unexpanded else '')


def completion_count(rows):
    rows = list(rows)
    return CompletionCount(sum(r.expanded for r in rows),
                           sum(r.expanded and r.state == '完了' for r in rows),
                           sum(not r.expanded for r in rows))


def assembly_dashboard_snapshot(orders, pending, pending_sub, today):
    """One fact per production order ID; serial groups scoped to machine model."""
    facts = {}
    by_series = defaultdict(list)
    by_product = defaultdict(list)
    counts = dict.fromkeys((*ASSEMBLY_STATES, '未展開', '未確認'), 0)
    for row in orders:
        oid = row['id']
        if oid in facts:
            continue
        expanded = bool(str(row['assembly_process'] or '').strip())
        state = str(row['state'] or '未確認') if expanded else '未展開'
        if state == '未着手':
            state = '計画'
        alerts = assembly_alerts(row, len(pending.get(oid, ())), today,
                                len(pending_sub.get(oid, ()))) if expanded else ()
        facts[oid] = fact = AssemblyRow(state, expanded, row['assembly_finish_date'] or '', alerts)
        counts[state if state in counts else '未確認'] += 1
        by_series[row['series']].append(fact)
        by_product[(row['series'], row['production_no'])].append(fact)
    return (facts, {key: completion_count(rows) for key, rows in by_series.items()},
            {key: completion_count(rows) for key, rows in by_product.items()},
            completion_count(facts.values()), counts)
