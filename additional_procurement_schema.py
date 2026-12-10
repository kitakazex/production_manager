"""Transactional schema preparation; does not register additional orders."""
import re

EXTRA = '''is_additional INTEGER NOT NULL DEFAULT 0 CHECK(is_additional IN (0,1)),
 route_id INTEGER NOT NULL DEFAULT 0 CHECK(typeof(route_id)='integer'),
 additional_quantity INTEGER,
 reason TEXT, proposer TEXT, approver TEXT, remarks TEXT,
 CHECK((is_additional=0 AND route_id=0) OR
 (is_additional=1 AND route_id>0 AND additional_quantity IS NOT NULL
 AND typeof(additional_quantity)='integer' AND additional_quantity>0
 AND length(trim(coalesce(reason,''),char(9)||char(10)||char(13)||' '||char(12288)))>0
 AND length(trim(coalesce(proposer,''),char(9)||char(10)||char(13)||' '||char(12288)))>0
 AND length(trim(coalesce(approver,''),char(9)||char(10)||char(13)||' '||char(12288)))>0)),'''

def ensure_additional_procurement_schema(c):
    if c.in_transaction: raise RuntimeError('Pending transaction')
    fk = c.execute('PRAGMA foreign_keys').fetchone()[0]
    c.execute('PRAGMA foreign_keys=OFF')
    try:
        c.execute('BEGIN IMMEDIATE')
        old = c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='procurements'").fetchone()[0]
        cols = [r[1] for r in c.execute('PRAGMA table_info(procurements)')]
        if 'is_additional' in cols:
            required = {'is_additional','route_id','additional_quantity','reason','proposer','approver','remarks'}
            indexes = {r[1] for r in c.execute('PRAGMA index_list(procurements)')}
            if not required <= set(cols) or not {'idx_normal_procurement','idx_additional_route_step'} <= indexes:
                raise RuntimeError('Incomplete additional procurement schema')
            c.commit()
            return False
        if c.execute('PRAGMA foreign_key_check').fetchall(): raise RuntimeError('Existing orphan data')
        new, n = re.subn(r'UNIQUE\s*\(\s*part_id\s*,\s*process_order\s*\)\s*,', EXTRA, old, flags=re.I)
        if n != 1: raise RuntimeError('Unexpected schema')
        new,n = re.subn(r'^CREATE TABLE\s+"?procurements"?', 'CREATE TABLE procurements_e5_new',new, count=1,flags=re.I)
        if n != 1: raise RuntimeError('Unexpected table name')
        objects = c.execute("SELECT sql FROM sqlite_master WHERE tbl_name='procurements' AND type IN ('index','trigger') AND sql IS NOT NULL").fetchall()
        seq = c.execute("SELECT seq FROM sqlite_sequence WHERE name='procurements'").fetchone()
        c.execute(new)
        names=','.join('"'+x.replace('"','""')+'"' for x in cols)
        c.execute(f'INSERT INTO procurements_e5_new({names}) SELECT {names} FROM procurements')
        c.execute('DROP TABLE procurements')
        c.execute('ALTER TABLE procurements_e5_new RENAME TO procurements')
        for (sql,) in objects: c.execute(sql)
        c.execute('CREATE UNIQUE INDEX idx_normal_procurement ON procurements(part_id,process_order) WHERE is_additional=0')
        c.execute('CREATE UNIQUE INDEX idx_additional_route_step ON procurements(part_id,route_id,process_order) WHERE is_additional=1')
        if seq:
            c.execute("DELETE FROM sqlite_sequence WHERE name='procurements'")
            c.execute("INSERT INTO sqlite_sequence(name,seq) VALUES('procurements',?)",seq)
        if c.execute('PRAGMA foreign_key_check').fetchall(): raise RuntimeError('Foreign key violation')
        c.commit()
    except Exception:
        c.rollback(); raise
    finally: c.execute(f'PRAGMA foreign_keys={fk}')
    return True

