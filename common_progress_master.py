"""Approved status percentages; dynamic engineering progress remains separate."""
from progress_logistics import PERCENT
from procurement_types import PROCUREMENT_TYPES

STATUS_PROGRESS = {'未手配':0,'手配済':25,'発注済':25, **PERCENT}
STATUS_PROGRESS.update({'入庫':85,'入庫確認済':85,'入庫済（確認）':85})
STANDARD_STATUSES = ('未手配','手配済','発注済','着手中',*PERCENT)

def seed_standard_choices(conn, now):
    for category, values in (('procurement_type',PROCUREMENT_TYPES),('status',STANDARD_STATUSES)):
        for i,value in enumerate(values,1):
            progress = STATUS_PROGRESS.get(value) if category == 'status' else None
            conn.execute("""INSERT OR IGNORE INTO choice_masters(category,value,sort_order,progress_percent,created_at,updated_at)
                VALUES(?,?,?,?,?,?)""",(category,value,i*10,progress,now,now))
            if category == 'status':
                conn.execute("""UPDATE choice_masters SET progress_percent=?,updated_at=?
                    WHERE category='status' AND value=? AND progress_percent IS NOT ?""",(progress,now,value,progress))
    for alias in ('入庫','入庫確認済','入庫済（確認）'):
        conn.execute("""UPDATE choice_masters SET progress_percent=85,updated_at=?
            WHERE category='status' AND value=? AND progress_percent IS NOT 85""",(now,alias))
