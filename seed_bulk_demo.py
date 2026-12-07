"""Explicit, additive demo seed. Never overwrite existing business records."""
import argparse
import sqlite3
from datetime import datetime, date
from pathlib import Path
from working_calendar_store import ensure_calendar_tables
from bulk_procurement_candidates import ensure_candidate_settings
from assembly_master_store import ensure_assembly_master_tables
from working_calendar import WorkingCalendar

SERIES = 'DEMO-BULK-MODEL'
COMMON = 'COMMON-001'
ORDERS = [(f'DEMO-BULK-{i:03}', q, d) for i,(q,d) in enumerate([(10,'2026-12-18'),(20,'2026-12-25'),(15,'2027-01-15'),(25,'2027-01-22'),(5,'2027-01-29')],1)]
MARKER = 'Fix22-C1 demo seed'

def seed(conn):
    conn.execute('PRAGMA foreign_keys=ON')
    ensure_calendar_tables(conn)
    ensure_candidate_settings(conn)
    ensure_assembly_master_tables(conn)
    now = datetime.now().isoformat(timespec='seconds')
    def insert(table, **values):
        return conn.execute(f'INSERT INTO {table} ({", ".join(values)}) VALUES ({", ".join("?" for _ in values)})', tuple(values.values())).lastrowid
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        names = [x[0] for x in ORDERS]
        placeholders = ','.join('?' for _ in names)
        existing = conn.execute(f'SELECT production_no,notes FROM production_orders WHERE production_no IN ({placeholders})', names).fetchall()
        if existing:
            if len(existing)==len(names) and all(r[1]==MARKER for r in existing):
                return False
            raise ValueError('検証用製番が既存データと競合しています。追加を中止しました。')
        part_names = [COMMON]+[f'{n}-P01' for n in names]
        p = ','.join('?' for _ in part_names)
        for table in ('parts','route_masters','bulk_procurement_settings'):
            if conn.execute(f'SELECT 1 FROM {table} WHERE part_no IN ({p})',part_names).fetchone():
                raise ValueError('検証用品番が既存データと競合しています。追加を中止しました。')
        if conn.execute('SELECT 1 FROM assembly_process_masters WHERE series=?',(SERIES,)).fetchone():
            raise ValueError('検証用機種が既存データと競合しています。追加を中止しました。')
        cal=WorkingCalendar.load(conn)
        stamps=dict(created_at=now,updated_at=now)
        mid=insert('assembly_process_masters',series=SERIES,assembly_process='DEMO-ASSY',process_order=10,process_name='デモ組立',lead_time_days=2,collection_gap_days=1,issue_lead_days=1,assembly_gap_days=1,notes=MARKER,**stamps)
        for pn in part_names:
            rid=insert('route_masters',part_no=pn,route_name='デモ標準工程',notes=MARKER,**stamps)
            for seq,detail,lt in [(10,'機械加工',3),(20,'検査',1)]:
                insert('route_master_steps',route_master_id=rid,process_order=seq,procurement_type='加工',processing_details=detail,lead_time_days=lt,notes=MARKER,**stamps)
        insert('bulk_procurement_settings',part_no=COMMON,minimum_quantity=30)
        for n,q,deadline in ORDERS:
            due=cal.previous_working_day(date.fromisoformat(deadline),inclusive=True)
            collect=cal.add_working_days(due,1); issue=cal.add_working_days(collect,1); start=cal.add_working_days(issue,1); finish=cal.add_working_days(start,1)
            oid=insert('production_orders',series=SERIES,production_no=n,assembly_process=f'ID-{mid:03}',delivery_user='架空デモ顧客',due_date=finish.isoformat(),parts_completion_date=collect.isoformat(),parts_issue_start_date=issue.isoformat(),parts_issue_end_date=issue.isoformat(),assembly_start_date=start.isoformat(),assembly_finish_date=finish.isoformat(),notes=MARKER,**stamps)
            insert('assembly_plan_master_links',production_order_id=oid,master_id=mid,linked_at=now)
            for pn,qty,name in [(COMMON,q,'共通ブラケット'),(f'{n}-P01',1,'個別部品')]:
                pid=insert('parts',production_order_id=oid,part_no=pn,part_name=name,quantity=qty,drawing_no=f'DWG-{pn}',material='SS400',notes=MARKER,**stamps)
                for seq,detail,lt in [(10,'機械加工',3),(20,'検査',1)]:
                    insert('procurements',part_id=pid,process_order=seq,procurement_type='加工',processing_details=detail,status='未手配',notes=MARKER,**stamps)
        if conn.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('外部キー整合性違反。追加を中止しました。')
    return True

def main():
    parser=argparse.ArgumentParser(description='既存データを保持して架空デモを追加します。アプリを閉じて実行してください。')
    parser.add_argument('--db',type=Path,default=Path(__file__).resolve().parent/'data'/'production.db')
    parser.add_argument('--yes',action='store_true')
    args=parser.parse_args()
    if not args.db.is_file(): parser.error('DBが存在しません。')
    if not args.yes and input(f'{args.db}\n架空デモを追加しますか？ [y/N] ').lower()!='y': return
    backup=args.db.with_name(args.db.stem+'_before_demo_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f')+'.db')
    with sqlite3.connect(args.db) as conn:
        with sqlite3.connect(backup) as target: conn.backup(target)
        print('バックアップ:',backup)
        print('追加完了' if seed(conn) else '登録済みのため追加なし')
if __name__=='__main__': main()
