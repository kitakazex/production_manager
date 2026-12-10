"""Identity corrections inside the caller's transaction."""
def validate_identity(conn, existing, data):
    number, series, process = (data[k] for k in ('production_no','series','assembly_process'))
    if not number or not series:
        raise ValueError('機種と製番は必須です。')
    old_number = existing['production_no'] if existing else number
    rid = existing['id'] if existing else -1
    siblings = list(conn.execute('SELECT * FROM production_orders WHERE production_no=? AND id<>?', (old_number,rid)))
    if existing and number != old_number and conn.execute('SELECT 1 FROM production_orders WHERE production_no=?',(number,)).fetchone():
        raise ValueError('変更先の製番は既に存在します。')
    if existing and series != existing['series']:
        if siblings or conn.execute('SELECT 1 FROM parts WHERE production_order_id=?',(rid,)).fetchone():
            raise ValueError('複数工程・部品表がある機種変更は未対応です。関連情報を整理してください。')
    if any(r['series'] != series for r in siblings):
        raise ValueError('同じ製番に異なる機種を登録できません。')
    if (not process and siblings) or any(not r['assembly_process'] for r in siblings):
        raise ValueError('未展開の製番は工程マスタから展開してください。')
    if existing and process != existing['assembly_process']:
        if conn.execute('SELECT 1 FROM parts WHERE production_order_id=?',(rid,)).fetchone() or (series == existing['series'] and conn.execute('SELECT 1 FROM assembly_plan_master_links WHERE production_order_id=?',(rid,)).fetchone()):
            raise ValueError('関連する部品表または工程マスタがあるため工程変更はできません。')
    if not process and any(data.get(k) for k in ('parts_completion_date','parts_issue_start_date','parts_issue_end_date','assembly_start_date','assembly_finish_date','witness_date','shipping_date')):
        raise ValueError('未展開で登録する場合は工程日程を未設定にしてください。')
    if existing and series != existing['series']:
        conn.execute('DELETE FROM assembly_plan_master_links WHERE production_order_id=?',(rid,))
    if existing and number != old_number:
        # Current bulk demand contains a redundant number. Historical JSON is not rewritten.
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bulk_procurement_demands'").fetchone():
            conn.execute('UPDATE bulk_procurement_demands SET production_no=? WHERE part_id IN (SELECT pt.id FROM parts pt JOIN production_orders p ON p.id=pt.production_order_id WHERE p.production_no=?)',(number,old_number))
        conn.execute('UPDATE production_orders SET production_no=?, updated_at=? WHERE production_no=? AND id<>?',(number,data['_updated_at'],old_number,rid))
