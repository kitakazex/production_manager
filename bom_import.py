"""Legacy BOM import: preserve active bulk demand identities and snapshots."""
from datetime import datetime
from item_master import fill_item_fields
from procurement_conflicts import active_bulk_number, check_part_progress_for_removal, ProcurementConflict

def upsert_bom_rows(conn, rows, source_file, normalize_assembly_process, parse_date, statuses):
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        return _upsert_bom_rows(conn, rows, source_file, normalize_assembly_process, parse_date, statuses)

def _upsert_bom_rows(conn, rows, source_file, normalize_assembly_process, parse_date, statuses):
    """従来BOM取込を部品＋初期手配へ振り分ける互換インポート。"""
    now = datetime.now().isoformat(timespec="seconds")
    conflict_filter = " WHERE is_additional=0" if "is_additional" in {r[1] for r in conn.execute("PRAGMA table_info(procurements)")} else ""
    count = 0
    errors: list[str] = []
    for i, row in enumerate(rows, start=1):
        prod = str(row.get("production_no", "")).strip()
        process = str(row.get("assembly_process", "")).strip()
        part_no = str(row.get("part_no", "")).strip()
        if not prod or not process or not part_no:
            errors.append(f"{i}行目: 製番・組立工程・品番のいずれかが空です")
            continue
        order = conn.execute(
            "SELECT id, assembly_process FROM production_orders WHERE production_no=? AND assembly_process=?",
            (prod, process),
        ).fetchone()
        # 表記揺れを吸収する。例: 1 / No1 / No.1 / 組立No.1。
        if not order:
            candidates = conn.execute(
                "SELECT id, assembly_process FROM production_orders WHERE production_no=?",
                (prod,),
            ).fetchall()
            process_key = normalize_assembly_process(process)
            matched = [r for r in candidates if normalize_assembly_process(r["assembly_process"]) == process_key]
            if len(matched) == 1:
                order = matched[0]
            elif len(matched) > 1:
                names = ", ".join(str(r["assembly_process"]) for r in matched)
                errors.append(
                    f"{i}行目: 製番 {prod} の組立工程 {process} は複数候補に一致します（{names}）"
                )
                continue
        if not order:
            registered = conn.execute(
                "SELECT assembly_process FROM production_orders WHERE production_no=? ORDER BY assembly_process",
                (prod,),
            ).fetchall()
            choices = ", ".join(str(r["assembly_process"]) for r in registered) or "登録なし"
            errors.append(
                f"{i}行目: 製番 {prod} × 組立工程 {process} が生産計画にありません。登録済み工程: {choices}"
            )
            continue
        try:
            quantity = int(float(row.get("quantity") or 1))
        except (TypeError, ValueError):
            errors.append(f"{i}行目: 数量を整数として解釈できません")
            continue
        if quantity < 0:
            errors.append(f"{i}行目: 数量は0以上で入力してください")
            continue

        # BOM再取り込みで組立工程が変更された場合は、既存部品を新しい
        # 生産計画（製番 × 組立工程）へ移動する。部品IDを維持するため、
        # 配下の持ち回り手配工程もそのまま引き継がれる。
        part = conn.execute(
            "SELECT id FROM parts WHERE production_order_id=? AND part_no=?",
            (order["id"], part_no),
        ).fetchone()
        if not part:
            existing_parts = conn.execute(
                """
                SELECT pt.id, po.assembly_process
                FROM parts pt
                JOIN production_orders po ON po.id = pt.production_order_id
                WHERE po.production_no=? AND pt.part_no=?
                ORDER BY po.assembly_process, pt.id
                """,
                (prod, part_no),
            ).fetchall()
            if len(existing_parts) == 1:
                part = existing_parts[0]
                bulk = active_bulk_number(conn, part["id"])
                if bulk:
                    errors.append(f"{i}行目: {prod} / {part_no} はまとめ手配 {bulk} に登録済みです。組立工程の移動は行いません。構成編集・計画取消を確認してください。")
                    continue
                try:
                    check_part_progress_for_removal(conn, part["id"])
                except ProcurementConflict as exc:
                    errors.append(f"{i}行目: {prod} / {part_no}：{exc}")
                    continue
                conn.execute(
                    "UPDATE parts SET production_order_id=?, updated_at=? WHERE id=?",
                    (order["id"], now, part["id"]),
                )
            elif len(existing_parts) > 1:
                processes = ", ".join(str(r["assembly_process"]) for r in existing_parts)
                errors.append(
                    f"{i}行目: 製番 {prod}・品番 {part_no} が複数の組立工程に登録済みのため、"
                    f"更新先を特定できません（{processes}）"
                )
                continue

        if part:
            bulk = active_bulk_number(conn, part["id"])
            if bulk:
                errors.append(f"{i}行目: {prod} / {part_no} はまとめ手配 {bulk} に登録済みです。部品要求と初期手配を維持します。構成編集・計画取消を確認してください。")
                continue
            try:
                check_part_progress_for_removal(conn, part["id"])
            except ProcurementConflict as exc:
                errors.append(f"{i}行目: {prod} / {part_no}：{exc}")
                continue
            conn.execute(
                """
                UPDATE parts SET
                    part_name=?, quantity=?, drawing_no=?, material=?, notes=?, updated_at=?
                WHERE id=?
                """,
                (str(row.get("part_name") or "").strip(), quantity,
                 str(row.get("drawing_no") or "").strip(),
                 str(row.get("material") or "").strip(),
                 str(row.get("notes") or "").strip(), now, part["id"]),
            )
        else:
            name, material = fill_item_fields(conn, part_no, str(row.get("part_name") or "").strip(), str(row.get("material") or "").strip())
            cur = conn.execute(
                """
                INSERT INTO parts (
                    production_order_id, part_no, part_name, quantity,
                    drawing_no, material, notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (order["id"], part_no, name,
                 quantity, str(row.get("drawing_no") or "").strip(),
                 material,
                 str(row.get("notes") or "").strip(), now, now),
            )
            part = {"id": cur.lastrowid}

        status = str(row.get("status") or "未手配").strip()
        if status not in statuses:
            status = "未手配"
        # 従来BOMの発注情報は工程順10の「初期手配」として保持する。
        conn.execute(
            f"""
            INSERT INTO procurements (
                part_id, process_order, procurement_type, processing_details,
                vendor, due_date, issue_date, status, notes, created_at, updated_at
            ) VALUES (?, 10, '加工', '初期手配', ?, ?, ?, ?, '', ?, ?)
            ON CONFLICT(part_id, process_order){conflict_filter} DO UPDATE SET
                vendor=excluded.vendor,
                due_date=excluded.due_date,
                issue_date=excluded.issue_date,
                status=excluded.status,
                updated_at=excluded.updated_at
            """,
            (part["id"], str(row.get("vendor") or "").strip(),
             parse_date(row.get("due_date")), parse_date(row.get("issue_date")),
             status, now, now),
        )
        count += 1

    conn.execute(
        "INSERT INTO import_history(imported_at, source_file, row_count, notes) VALUES (?, ?, ?, ?)",
        (now, source_file, count, "Phase 1 BOM互換取り込み\n" + "\n".join(errors[:20])),
    )
    return count, errors
