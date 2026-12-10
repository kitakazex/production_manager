"""Explicit supply identity and immutable issue-time source snapshot (Fix23-B)."""
import json
from dataclasses import dataclass


class SourceError(ValueError):
    pass


@dataclass(frozen=True)
class SourceKey:
    kind: str
    source_id: int
    route_id: int = 0

    def __post_init__(self):
        if (self.kind not in ('individual', 'individual_additional', 'bulk', 'bulk_additional')
                or type(self.source_id) is not int or self.source_id <= 0
                or type(self.route_id) is not int
                or (self.route_id <= 0 if self.kind == 'individual_additional' else self.route_id != 0)):
            raise SourceError('手配元の識別情報が不正です。')


def ensure_work_order_sources(conn):
    with conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS mes_work_order_sources (
            work_order_id INTEGER PRIMARY KEY REFERENCES mes_work_orders(id) ON DELETE RESTRICT,
            kind TEXT NOT NULL,
            part_id INTEGER REFERENCES parts(id) ON DELETE RESTRICT,
            route_id INTEGER NOT NULL DEFAULT 0,
            bulk_order_id INTEGER REFERENCES bulk_procurement_orders(id) ON DELETE RESTRICT,
            bulk_addition_id INTEGER REFERENCES bulk_procurement_additions(id) ON DELETE RESTRICT,
            snapshot_json TEXT NOT NULL,
            CHECK ((kind='individual' AND part_id IS NOT NULL AND route_id=0 AND bulk_order_id IS NULL AND bulk_addition_id IS NULL)
              OR (kind='individual_additional' AND part_id IS NOT NULL AND route_id>0 AND bulk_order_id IS NULL AND bulk_addition_id IS NULL)
              OR (kind='bulk' AND part_id IS NULL AND route_id=0 AND bulk_order_id IS NOT NULL AND bulk_addition_id IS NULL)
              OR (kind='bulk_additional' AND part_id IS NULL AND route_id=0 AND bulk_order_id IS NOT NULL AND bulk_addition_id IS NOT NULL)))''')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_mes_source_part ON mes_work_order_sources(part_id,route_id)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_mes_source_bulk ON mes_work_order_sources(bulk_order_id,bulk_addition_id)')


def _rows(conn, sql, args):
    cur = conn.execute(sql, args)
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur]


def read_source(conn, key):
    """Read current supply, never infer allocation or fill absent dates."""
    if key.kind.startswith('individual'):
        rows = _rows(conn, '''SELECT p.id AS part_id,p.part_no,p.quantity,p.part_name,
            o.id AS production_order_id,o.production_no,o.assembly_process,o.parts_completion_date
            FROM parts p JOIN production_orders o ON o.id=p.production_order_id WHERE p.id=?''', (key.source_id,))
        if not rows:
            raise SourceError('部品が存在しません。')
        result = rows[0]
        additional = key.kind == 'individual_additional'
        if not additional and conn.execute('SELECT 1 FROM bulk_procurement_demands WHERE part_id=?', (key.source_id,)).fetchone():
            raise SourceError('通常手配はまとめ手配に組み込まれています。')
        steps = _rows(conn, '''SELECT * FROM procurements WHERE part_id=? AND is_additional=? AND route_id=? ORDER BY process_order,id''', (key.source_id, int(additional), key.route_id))
        if not steps:
            raise SourceError('対象の手配工程が存在しません。')
        if additional:
            fields = ('additional_quantity','reason','proposer','approver','remarks')
            metadata = {f:steps[0][f] for f in fields}
            if any(any(s[f]!=metadata[f] for f in fields) for s in steps):
                raise SourceError('追加手配経路の登録情報が不一致です。')
            result.update(metadata, quantity=metadata['additional_quantity'])
        result['steps'] = steps
    else:
        addition = key.kind == 'bulk_additional'
        if addition:
            rows = _rows(conn, '''SELECT a.*,o.order_no,o.part_no FROM bulk_procurement_additions a
                JOIN bulk_procurement_orders o ON o.id=a.bulk_order_id
                WHERE a.id=? AND NOT EXISTS (SELECT 1 FROM bulk_procurement_cancellations c WHERE c.bulk_order_id=o.id)''', (key.source_id,))
        else:
            rows = _rows(conn, '''SELECT o.* FROM bulk_procurement_orders o WHERE o.id=?
                AND NOT EXISTS (SELECT 1 FROM bulk_procurement_cancellations c WHERE c.bulk_order_id=o.id)''', (key.source_id,))
        if not rows:
            raise SourceError('有効なまとめ手配が存在しません。')
        result = rows[0]
        result['bulk_order_id'] = result['bulk_order_id'] if addition else result['id']
        raw = json.loads(result['route_json'])
        result['steps'] = raw if addition else raw[2]
        if not result['steps']:
            raise SourceError('対象の手配工程が存在しません。')
    if type(result['quantity']) is not int or result['quantity'] <= 0:
        raise SourceError('手配数量が不正です。')
    result.update(kind=key.kind, source_id=key.source_id, route_id=key.route_id)
    return result


def link_work_order(conn, work_order_id, key, expected):
    """Caller owns transaction (BEGIN IMMEDIATE before creating the new order).

    No automatic linking of legacy orders. No commit, no issuance, no allocation.
    A later issuing service must create order, link and operations atomically.
    """
    if not conn.in_transaction:
        raise SourceError('製作指示の登録トランザクションが必要です。')
    current = read_source(conn, key)
    if current != expected:
        raise SourceError('手配内容が変更されました。再確認してください。')
    row = conn.execute('SELECT part_no FROM mes_work_orders WHERE id=?', (work_order_id,)).fetchone()
    if not row or row[0] != current['part_no']:
        raise SourceError('製作指示と手配元の品番が一致しません。')
    if conn.execute('SELECT 1 FROM mes_work_order_operations WHERE work_order_id=?', (work_order_id,)).fetchone():
        raise SourceError('既存工程を持つ製作指示は自動接続できません。')
    conn.execute('''INSERT INTO mes_work_order_sources(work_order_id,kind,part_id,route_id,bulk_order_id,bulk_addition_id,snapshot_json)
        VALUES(?,?,?,?,?,?,?)''', (work_order_id,key.kind,current.get('part_id'),key.route_id,current.get('bulk_order_id'),
        key.source_id if key.kind=='bulk_additional' else None,json.dumps(current,ensure_ascii=False)))


def get_work_order_source(conn, work_order_id):
    row = conn.execute('SELECT snapshot_json FROM mes_work_order_sources WHERE work_order_id=?', (work_order_id,)).fetchone()
    return json.loads(row[0]) if row else None
