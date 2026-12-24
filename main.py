from __future__ import annotations

import csv
import io
import json
import re
import shutil
import sqlite3
import sys
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from collections import defaultdict
from pathlib import Path
from typing import Any

from openpyxl.chart import BarChart, Reference
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

import pandas as pd
from work_order_handoffs import (create_work_order_handoff_tables, register_handoff,
    handoff_total, received_total, operation_display_state, list_handoffs, next_operation,
    update_handoff, delete_handoff, WorkOrderHandoffError)
from work_order_quantities import (create_work_order_quantity_tables, list_quantity_records,
    quantity_totals, register_quantity_record, available_input_quantity,
    list_quantity_inconsistencies, update_quantity_record, delete_quantity_record, WorkOrderQuantityError)
from work_orders import create_work_order_tables, register_work_order, list_work_orders, WorkOrderError
from work_order_source_display import source_production_labels
from work_order_plan_view import operation_dates, can_expand_independent_route
from workflow_navigation import WorkflowNavigation
from work_order_search import filter_work_orders, source_part_names, display_part_names
from mes_route_planning import (ensure_plan_columns, list_matching_masters,
                                preview_route, expand_route, MesRoutePlanningError)
from work_order_deliveries import (create_work_order_delivery_tables, register_delivery,
    delivery_summary, list_deliveries, update_delivery, delete_delivery, WorkOrderDeliveryError)
from work_order_operations import (create_work_order_operation_tables, list_order_operations,
    register_order_operation, order_operation_can_start, update_order_operation_state, WorkOrderOperationError)
from manufacturing_flow import (create_tables, add_step, assign_owner, can_start, set_step_state,
                                list_steps, next_milestone, record_milestone, FlowError, STATES, OWNERS)
from assembly_master_store import ensure_assembly_master_tables, format_assembly_master_id
from assembly_actuals import update_assembly_state, ASSEMBLY_STATES
from assembly_attention import assembly_warning, pending_parts, pending_sub_assys
from assembly_master_ui import AssemblyMastersWidget
from working_calendar_store import ensure_calendar_tables
from working_calendar_ui import WorkingCalendarWidget
from bulk_procurement_candidates import ensure_candidate_settings
from procurement_conflicts import check_individual_progress, check_additional_progress, ProcurementConflict, active_bulk_number, protection_reasons, check_part_progress_for_removal
from bom_import import upsert_bom_rows as import_bom_rows
from bulk_progress_view import bulk_progress_view, filter_supply_focus
from bulk_execution_view import bulk_execution_index, bulk_execution_text
from admin_mode import AdminMode
from progress_tree_start import split_label
from progress_reverse_start import display_status
from progress_attention import attention_index, attention_judgement, is_late, operation_attention
from progress_attention_context import investigation_text
from common_progress_master import STATUS_PROGRESS as STANDARD_PROGRESS
from assembly_supply_actuals import ensure_assembly_supply_actuals, supply_records, resolve_supply_target, update_supply_stage, STATES as ASSEMBLY_LOGISTICS_STATES
from progress_logistics import STAGES as LOGISTICS_STAGES, PERCENT as LOGISTICS_PERCENT, label as logistics_label, final_procurement, set_stage, is_final_link, canonical_stage
from progress_procurement_route import (route_progress_text, started_procurement_ids, selected_route_progress,
    normal_part_progress_index, order_progress_index, aggregate_progress)
from progress_completion import completed_procurement_ids, projected_status, projected_progress, stored_status
from progress_quantity_projection import LABELS as QUANTITY_LABELS, quantity_labels
from progress_delivery_projection import LABELS as DELIVERY_LABELS, delivery_labels
from processing_master import display_processing_content, procurement_stage_label
from procurement_step_edit import edit_choices, process_editable, edited_definition
from additional_procurement_ui import AdditionalProcurementDialog
from bulk_additional_procurement import bulk_source, list_bulk_additions, bulk_addition_detail
from additional_procurement_view import additional_quantities, additional_label, additional_detail
from bulk_procurement_ui import show_candidates, show_registered_orders
from history_tooltip_table import HistoryTooltipTable, ImmediateTooltipTree
from manual_part_entry_ui import show_manual_part_entry
from tabular_entry_ui import TabularEntryEditor, show_tabular_entry
from item_master import list_items
from item_master_ui import ItemMastersWidget
from manual_part_entry import write_part_template, FIELDS as PART_ENTRY_FIELDS, PartEntryError, preview_file_parts, insert_file_parts
from bulk_procurement_orders import ensure_bulk_orders, supply_list_rows, list_bulk_orders, order_details, released_requirement_history, release_history_text
from working_calendar import WorkingCalendar
from assembly_plan_expansion import (ensure_assembly_plan_links, preview_assembly_plan, expand_assembly_plan, resolve_customer_due_date, AssemblyExpansionError, preview_bulk_assembly, apply_bulk_assembly)
from procurement_requirements import (search_requirements, load_requirement_schedules,
    summarize_requirement_schedule, operation_working_days, requirement_delivery_deadline, load_standard_lead_times)
from procurement_expansion import preview_expansion, apply_expansion, ExpansionError
from procurement_schedule import response_delay, apply_production_procurement, preview_production_procurement, prepare_procurement_schedule, apply_procurement_schedule, ensure_procurement_plan_column, ProcurementScheduleError
from order_registration_schedule import preview_registration
from assembly_schedule import preview_assembly_schedule, schedule_context, apply_assembly_schedule, SETTINGS, preview_bulk_assembly_schedule, apply_bulk_assembly_schedule
from PySide6.QtCore import QDate, Qt, Signal, QSettings
from PySide6.QtGui import QAction, QColor, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QCheckBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QProgressBar,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

# アプリ表示用の開発版識別子。公開リリース番号は正式公開時に決定する。
# Phase/Step は開発履歴としてCHANGELOG.mdに記載し、画面には表示しない。
APP_NAME = "production_manager"
APP_VERSION = "0.1.0-dev"

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = APP_DIR / "data"
DB_PATH = DATA_DIR / "production.db"
SETTINGS_PATH = DATA_DIR / "settings.json"

STATUSES = ["未手配", "発注済", "納入済", "入庫済", "出庫済"]
ORDER_STATES = list(ASSEMBLY_STATES)

BOM_HEADER_ALIASES = {
    "production_no": ["製番", "製造番号", "工番", "jobno", "jobnumber", "job_no"],
    "part_no": ["品番", "部品番号", "部品コード", "partno", "partnumber", "part_no"],
    "drawing_no": ["図番", "図面番号", "図面No", "drawingno", "drawingnumber", "drawing_no"],
    "material": ["材質", "材料", "素材", "material"],
    "notes": ["備考", "注記", "メモ", "notes", "remarks"],
    "part_name": ["品名", "部品名", "部品名称", "description", "partname"],
    "assembly_process": ["組立工程ID", "組立工程", "組立工程名", "組立工程番号", "組立工程No", "組立工程NO", "組立No", "組立NO", "組立番号", "工程", "工程名", "工程番号", "工程No", "工程NO", "組立ライン", "assemblyprocess", "assembly_process", "process"],
    "quantity": ["数量", "個数", "必要数量", "手配個数", "必要数", "qty", "quantity"],
    "vendor": ["発注先・作業区", "発注先", "仕入先", "ws", "vendor", "supplier"],
    "due_date": ["計画納期", "納期", "回答納期", "部品納期", "duedate", "due_date", "delivery"],
    "issue_date": ["出庫予定日", "出庫予定", "払出予定日", "issuedate", "issue_date"],
    "status": ["状態", "ステータス", "status", "progress"],
}


PROCUREMENT_HEADER_ALIASES = {
    "supply_kind": ["手配種別"],
    "production_no": ["製番", "製造番号", "工番", "jobno", "jobnumber", "job_no"],
    "assembly_process": ["組立工程ID", "組立工程", "工程", "組立ライン", "assemblyprocess"],
    "part_no": ["品番", "部品番号", "partno", "partnumber", "part_no"],
    "process_order": ["工程順", "加工順", "順番", "processorder", "sequence", "seq"],
    "procurement_type": ["手配区分", "区分", "手配種別", "type", "procurementtype"],
    "processing_details": ["加工内容", "製作工程", "工程内容", "処理内容", "加工", "processingdetails", "operation"],
    "vendor": ["発注先・作業区", "発注先", "仕入先", "加工先", "ws", "vendor", "supplier"],
    "due_date": ["計画納期", "納期", "工程納期", "duedate", "due_date", "delivery"],
    "requested_due_date": ["指示納期", "要求納期", "requested_due_date"],
    "response_due_date": ["回答納期", "response_due_date"],
    "planned_start_date": ["着手予定日", "着手予定", "planned_start_date"],
    "issue_date": ["出庫予定日", "出庫予定", "払出予定日", "issuedate", "issue_date"],
    "actual_received_date": ["実績入荷日", "入荷実績", "入荷日", "受入日", "receiveddate", "actualreceiveddate"],
    "status": ["登録状態", "状態", "ステータス", "status", "progress"],
    "notes": ["備考", "注記", "メモ", "notes", "remarks"],
}

VENDOR_MASTER_HEADER_ALIASES = {
    "vendor_code": ["コード", "発注先コード", "仕入先コード", "加工先コード", "vendorcode", "suppliercode", "code"],
    "vendor_name": ["発注先・作業区名称", "発注先名称", "発注先名", "仕入先名称", "加工先名称", "vendorname", "suppliername", "name"],
    "owner_kind": ["担当区分", "ownerkind"],
    "notes": ["備考", "注記", "メモ", "notes", "remarks"],
}

ROUTE_MASTER_HEADER_ALIASES = {
    "part_no": ["品番", "部品番号", "partno", "partnumber", "part_no"],
    "route_name": ["工程マスタ名", "持ち回り名", "ルート名", "route", "routename"],
    "process_order": ["工程順", "加工順", "順番", "processorder", "sequence", "seq"],
    "procurement_type": ["手配区分", "区分", "手配種別", "type", "procurementtype"],
    "processing_details": ["加工内容", "製作工程", "工程内容", "処理内容", "加工", "processingdetails", "operation"],
    "vendor": ["標準発注先・作業区", "標準発注先", "発注先", "仕入先", "加工先", "vendor", "supplier"],
    "lead_time_days": ["標準LT（日）", "標準LT", "標準リードタイム日数", "標準リードタイム", "リードタイム日数", "leadtime", "lead_time_days"],
    "notes": ["工程備考", "備考", "注記", "メモ", "notes", "remarks"],
    "master_notes": ["マスタ備考"],
}

ORDER_HEADER_ALIASES = {
    "series": ["機種", "シリーズ", "製品シリーズ", "機種名", "series", "model"],
    "production_no": ["製番", "製造番号", "工番", "jobno", "jobnumber", "job_no"],
    "delivery_user": ["納入先ユーザー", "納入先", "ユーザー", "客先", "顧客名", "エンドユーザー", "deliveryuser", "customer", "enduser"],
    "due_date": ["顧客納期", "納期", "客先納期", "customerduedate", "due_date"],
    "assembly_process": ["組立工程ID", "組立工程", "工程", "組立ライン", "assemblyprocess", "process"],
    "parts_completion_date": ["部品集結日", "部品集結", "部品完成日", "部品終結日", "部品揃い日", "partscompletiondate"],
    "parts_issue_start_date": ["部品出庫開始日", "出庫開始", "出庫開始日", "払出開始日", "partsissuestartdate"],
    "parts_issue_end_date": ["部品出庫完了日", "出庫完了", "出庫完了日", "払出完了日", "partsissueenddate"],
    "assembly_start_date": ["組立開始日", "組立開始", "組立着手日", "assemblystartdate"],
    "assembly_finish_date": ["組立完了予定日", "組立完了予定", "工程完了予定日", "assembly_finish_date"],
    "witness_date": ["立会日", "立会予定日", "検収立会日", "witnessdate"],
    "shipping_date": ["出荷予定日", "出荷日", "shippingdate", "shipdate"],
    "priority": ["優先度", "優先順位", "priority"],
    "state": ["状態", "進捗状態", "ステータス", "state", "status"],
    "notes": ["備考", "注記", "メモ", "notes", "remark", "remarks"],
}


def _mes_status_qcolor(name: str) -> QColor:
    """状態文字をテーマに合う色で表示する。"""
    app = QApplication.instance()
    dark = bool(app and app.palette().color(QPalette.Window).lightness() < 128)
    dark_colors = {"red": "#F18A63", "blue": "#83C5FF", "purple": "#D0B0F5",
                   "green": "#81D6A0", "darkorange": "#F5BA70", "black": "#E8EEF8"}
    light_colors = {"red": "#B84327"}
    return QColor((dark_colors if dark else light_colors).get(name, name))


def normalize_header(value: Any) -> str:
    text = "" if value is None else str(value)
    text = unicodedata.normalize("NFKC", text).strip().lower()
    text = re.sub(r"[\s_\-／/\\:：\(\)（）\[\]【】]+", "", text)
    return text


def normalize_assembly_process(value: Any) -> str:
    """組立工程表記を照合しやすい形へ正規化する。例: No.1 / NO1 / 1 → no1。"""
    text = "" if value is None else str(value)
    text = unicodedata.normalize("NFKC", text).strip().lower()
    text = text.replace("№", "no")
    text = re.sub(r"[\s_\-./／\\:：()（）\[\]【】]+", "", text)
    # Excelで数値セルとして読まれた 1.0 なども同じ工程として扱う。
    if re.fullmatch(r"\d+\.0+", text):
        text = text.split(".", 1)[0]
    text = re.sub(r"^(組立工程|組立|工程)", "", text)
    text = re.sub(r"^(no)", "", text)
    return text


def parse_date(value: Any) -> str | None:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, (datetime, date, pd.Timestamp)):
        return value.strftime("%Y-%m-%d")
    text = str(value).strip()
    if not text:
        return None
    parsed = pd.to_datetime(text, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.strftime("%Y-%m-%d")


EXCEL_DATE_COLUMNS = {
    "顧客納期", "部品集結日", "部品出庫開始日", "部品出庫完了日",
    "組立開始日", "組立完了予定日", "立会日", "出荷予定日", "納期", "計画納期", "着手予定日", "指示納期", "回答納期", "出庫予定日", "実績入荷日",
    "計画着手", "納品期限", "必要日", "登録時納品期限", "出庫日", "部品集結予定", "組立開始予定", "組立完了予定",
}


def _load_app_settings() -> dict[str, Any]:
    try:
        if SETTINGS_PATH.exists():
            data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except Exception:
        pass
    return {}


def _save_app_settings(settings: dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")


def _read_sql_dataframe(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> pd.DataFrame:
    return pd.read_sql_query(sql, conn, params=params)


def _progress_master(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute(
        "SELECT value, COALESCE(progress_percent, 0) FROM choice_masters WHERE category='status'"
    ).fetchall()
    result = {str(row[0]): int(row[1] or 0) for row in rows}
    from common_progress_master import STATUS_PROGRESS
    return {**result, **STATUS_PROGRESS}


def _prepare_excel_frames(db: "Database") -> dict[str, pd.DataFrame]:
    conn = db.conn
    from progress_procurement_snapshot import snapshot_projection
    from excel_execution_snapshot import execution_frames
    today = date.today()
    step_data, part_data = snapshot_projection(conn,today)

    orders = _read_sql_dataframe(conn, """
        SELECT
            po.series AS 機種,
            po.production_no AS 製番,
            po.delivery_user AS 納入先ユーザー,
            po.due_date AS 顧客納期,
            po.assembly_process AS 組立工程ID,
            COALESCE((SELECT m.process_name FROM assembly_plan_master_links l JOIN assembly_process_masters m ON m.id=l.master_id WHERE l.production_order_id=po.id),
                     (SELECT m.process_name FROM assembly_process_masters m WHERE m.series=po.series AND printf('ID-%03d',m.id)=po.assembly_process),
                     NULLIF(po.assembly_process,''),'（未展開）') AS 組立工程名,
            po.parts_completion_date AS 部品集結日,
            po.parts_issue_start_date AS 部品出庫開始日,
            po.parts_issue_end_date AS 部品出庫完了日,
            po.assembly_start_date AS 組立開始日,
            po.assembly_finish_date AS 組立完了予定日,
            po.witness_date AS 立会日,
            po.shipping_date AS 出荷予定日,
            po.priority AS 優先度,
            po.state AS 状態,
            po.notes AS 備考,
            COUNT(DISTINCT pt.id) AS 部品点数,
            COUNT(pr.id) AS 手配工程数
        FROM production_orders po
        LEFT JOIN parts pt ON pt.production_order_id=po.id
        LEFT JOIN procurements pr ON pr.part_id=pt.id
        GROUP BY po.id
        ORDER BY po.production_no, po.assembly_process
    """)

    parts = _read_sql_dataframe(conn, """
        SELECT
            pt.id AS _part_id,
            po.series AS 機種,
            po.production_no AS 製番,
            po.delivery_user AS 納入先ユーザー,
            po.assembly_process AS 組立工程ID,
            pt.part_no AS 品番,
            pt.part_name AS 品名,
            pt.quantity AS 数量,
            pt.drawing_no AS 図番,
            pt.material AS 材質,
            pt.notes AS 備考,
            COUNT(pr.id) AS 手配工程数,
            SUM(CASE WHEN pr.status='出庫済' THEN 1 ELSE 0 END) AS 完了工程数
        FROM parts pt
        JOIN production_orders po ON po.id=pt.production_order_id
        LEFT JOIN procurements pr ON pr.part_id=pt.id
        GROUP BY pt.id
        ORDER BY po.production_no, po.assembly_process, pt.part_no
    """)

    procurements = _read_sql_dataframe(conn, """
        SELECT
            pr.id AS _procurement_id,
            po.series AS 機種,
            po.production_no AS 製番,
            po.delivery_user AS 納入先ユーザー,
            po.assembly_process AS 組立工程ID,
            pt.part_no AS 品番,
            pt.part_name AS 品名,
            CASE WHEN pr.is_additional=1 THEN pr.additional_quantity ELSE pt.quantity END AS 手配個数,
            CASE WHEN pr.is_additional=1 THEN '追加' ELSE '通常' END AS 手配種別,
            pr.route_id AS 経路ID,
            pt.drawing_no AS 図番,
            pt.material AS 材質,
            pr.process_order AS 工程順,
            pr.procurement_type AS 手配区分,
            pr.processing_details AS 加工内容,
            pr.vendor AS "発注先・作業区",
            pr.planned_start_date AS 着手予定日,
            pr.due_date AS 計画納期,
            pr.requested_due_date AS 指示納期,
            pr.response_due_date AS 回答納期,
            pr.issue_date AS 出庫予定日,
            pr.actual_received_date AS 実績入荷日,
            pr.status AS 登録状態,
            po.parts_completion_date AS 部品集結日,
            po.parts_issue_start_date AS 部品出庫開始日,
            po.parts_issue_end_date AS 部品出庫完了日,
            pr.notes AS 備考
        FROM procurements pr
        JOIN parts pt ON pt.id=pr.part_id
        JOIN production_orders po ON po.id=pt.production_order_id
        ORDER BY po.production_no, po.assembly_process, pt.part_no, pr.is_additional, pr.route_id, pr.process_order
    """)

    for header in ("手配進捗／状態","供給元まとめ製番"):
        parts[header] = [part_data[pid][header] for pid in parts["_part_id"]]
    parts = parts.drop(columns=["_part_id"])
    from progress_quantity_projection import LABELS as quantity_headers
    from progress_delivery_projection import LABELS as delivery_headers
    projection_headers = ("状態","進捗率","判定","手配進捗率","手配進捗状態","供給元まとめ製番",*quantity_headers,*delivery_headers)
    ids = procurements.pop("_procurement_id")
    for header in projection_headers:
        procurements[header] = [step_data[pid][header] for pid in ids]
    # Mark covered normal rows as non-importable even though they remain a reference.
    procurements.loc[procurements["供給元まとめ製番"] != "", "手配種別"] = "まとめ手配参照"
    from procurement_schedule import response_delay
    procurements["回答差(日)"] = [response_delay(r,q) for r,q in zip(procurements["指示納期"],procurements["回答納期"])]
    # Match the UI's problem-only filter; raw records remain separately visible.
    attention = procurements.loc[[step_data[pid]["要対応"] for pid in ids]].copy() if len(ids) else procurements.copy()
    # Display and raw states are intentionally separate, with columns adjacent.
    cols = list(procurements.columns)
    for name in ("状態","進捗率","判定","手配進捗率","手配進捗状態"):
        cols.remove(name)
    pos = cols.index("登録状態") + 1
    cols[pos:pos] = ["状態","進捗率","判定","手配進捗率","手配進捗状態"]
    procurements = procurements[cols]
    attention = attention[cols]

    route_master = _read_sql_dataframe(conn, """
        SELECT
            rm.part_no AS 品番,
            COALESCE(im.part_name,'') AS 品名,
            COALESCE(im.material,'') AS 材質,
            rm.route_name AS 工程マスタ名,
            (SELECT COUNT(*) FROM route_master_steps c WHERE c.route_master_id=rm.id) AS 工程数,
            rms.process_order AS 工程順,
            rms.procurement_type AS 手配区分,
            rms.processing_details AS 加工内容,
            rms.vendor AS "標準発注先・作業区",
            rms.lead_time_days AS "標準LT（日）",
            rms.notes AS 工程備考,
            rm.notes AS マスタ備考
        FROM route_masters rm
        LEFT JOIN item_masters im ON im.part_no=rm.part_no
        LEFT JOIN route_master_steps rms ON rms.route_master_id=rm.id
        ORDER BY rm.part_no, rm.route_name, rms.process_order
    """)
    items = _read_sql_dataframe(conn, "SELECT part_no AS 品番, part_name AS 品名, material AS 材質 FROM item_masters ORDER BY part_no")
    # 組立工程マスタは品番工程マスタとは独立した標準情報。
    assembly_master = _read_sql_dataframe(conn, """
        SELECT m.id AS 工程ID, m.series AS 機種, m.process_order AS 標準工程順,
               m.process_name AS 工程名, COALESCE(m.assembly_kind,'未設定') AS 組立区分,
               CASE WHEN t.id IS NOT NULL THEN printf('ID-%03d',t.id) || ' / ' || t.process_name
                    WHEN m.assembly_kind='Sub Assy' THEN '未設定' ELSE '—' END AS 供給先Assy,
               m.lead_time_days AS "標準組立LT（日）",
               m.collection_gap_days AS "集結→出庫（日）",
               m.issue_lead_days AS "出庫LT（日）",
               m.assembly_gap_days AS "出庫→組立（日）", m.notes AS 備考
        FROM assembly_process_masters m LEFT JOIN assembly_process_masters t ON t.id=m.supply_to_master_id
        ORDER BY m.series COLLATE NOCASE, m.process_order, m.assembly_process
    """)
    assembly_master["工程ID"] = assembly_master["工程ID"].map(format_assembly_master_id)

    vendors = _read_sql_dataframe(conn, """
        SELECT vendor_code AS コード, vendor_name AS "発注先・作業区名称", notes AS 備考, CASE WHEN owner_kind IS NULL OR owner_kind='' THEN '未設定' ELSE owner_kind END AS 担当区分
        FROM vendor_masters ORDER BY vendor_code
    """)
    processing = _read_sql_dataframe(conn, """
        SELECT value AS 加工内容, sort_order AS 表示順
        FROM choice_masters WHERE category='processing_details' ORDER BY sort_order, value
    """)
    procurement_types = _read_sql_dataframe(conn, """
        SELECT value AS 手配区分, sort_order AS 表示順
        FROM choice_masters WHERE category='procurement_type' ORDER BY sort_order, value
    """)
    statuses = _read_sql_dataframe(conn, """
        SELECT value AS ステータス, sort_order AS 表示順,
               CASE WHEN value='着手中' THEN '25～69（変動）'
                    WHEN progress_percent IS NULL THEN '—' ELSE progress_percent END AS 進捗率
        FROM choice_masters WHERE category='status' ORDER BY sort_order, value
    """)

    persons = _read_sql_dataframe(conn, """
        SELECT value AS 人物, sort_order AS 表示順
        FROM choice_masters WHERE category='person' ORDER BY sort_order, value
    """)
    # Calendar settings are separate from calculated schedules; export the source tables only.
    calendar_frames = {}
    calendar_tables = {
        "標準稼働曜日": ("working_calendar_weekdays", """SELECT CASE weekday WHEN 0 THEN '月' WHEN 1 THEN '火' WHEN 2 THEN '水' WHEN 3 THEN '木' WHEN 4 THEN '金' WHEN 5 THEN '土' ELSE '日' END AS 曜日, CASE working WHEN 1 THEN '稼働日' ELSE '非稼働日' END AS 稼働区分 FROM working_calendar_weekdays ORDER BY weekday"""),
        "祝日": ("working_calendar_holidays", """SELECT day AS "国民の祝日・休日月日", name AS "国民の祝日・休日名称" FROM working_calendar_holidays ORDER BY day"""),
        "個別稼働日設定": ("working_calendar_overrides", """SELECT day AS 日付, CASE working WHEN 1 THEN '稼働日' ELSE '非稼働日' END AS 稼働区分, note AS 備考 FROM working_calendar_overrides ORDER BY day"""),
    }
    for name, (table, sql) in calendar_tables.items():
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            calendar_frames[name] = _read_sql_dataframe(conn, sql)

    return {
        "生産計画": orders,
        "部品表": parts,
        "手配": procurements,
        "要対応一覧": attention,
        **execution_frames(conn,today,_progress_master(conn)),
        "品目マスタ": items,
        "加工工程マスタ": route_master,
        "組立工程マスタ": assembly_master,
        "発注先マスタ": vendors,
        "加工内容マスタ": processing,
        "手配区分マスタ": procurement_types,
        "ステータスマスタ": statuses,
        "人物マスタ": persons,
        **calendar_frames,
    }


def _safe_table_name(index: int) -> str:
    return f"PMExportTable{index}"


def _style_export_workbook(writer: pd.ExcelWriter, frames: dict[str, pd.DataFrame], exported_at: datetime) -> None:
    wb = writer.book
    navy = "1F4E78"
    pale_blue = "D9EAF7"
    white = "FFFFFF"
    border_color = "D9E2F3"
    thin = Side(style="thin", color=border_color)
    header_fill = PatternFill("solid", fgColor=navy)
    header_font = Font(color=white, bold=True)

    # サマリー
    ws = wb["サマリー"]
    ws.sheet_view.showGridLines = False
    ws.freeze_panes = "A7"
    ws["A1"] = "生産管理 共有スナップショット"
    ws["A1"].font = Font(size=18, bold=True, color=navy)
    ws.merge_cells("A1:F1")
    ws["A2"] = "出力日時"
    ws["B2"] = exported_at
    ws["B2"].number_format = "yyyy/mm/dd hh:mm:ss"
    ws["A3"] = "データ基準"
    ws["B3"] = "出力時点のSQLiteデータ（参照用）"
    ws["A4"] = "注意"
    ws["B4"] = "参照用（編集は自動反映されません）。手配の「状態」は表示、「登録状態」は取込用。参照専用シートは取り込めません。"
    ws.merge_cells("B3:F3")
    ws.merge_cells("B4:F4")
    for cell in ("A2", "A3", "A4"):
        ws[cell].font = Font(bold=True, color=navy)

    orders = frames["生産計画"]
    procurements = frames["手配"]
    attention = frames["要対応一覧"]
    kpis = [
        ("生産計画", len(orders)),
        ("部品", len(frames["部品表"])),
        ("手配工程", len(procurements)),
        ("要対応", len(attention)),
    ]
    for col, (label, value) in enumerate(kpis, start=1):
        c1 = ws.cell(row=6, column=col)
        c2 = ws.cell(row=7, column=col)
        c1.value = label
        c2.value = value
        c1.fill = header_fill; c1.font = header_font; c1.alignment = Alignment(horizontal="center")
        c2.fill = PatternFill("solid", fgColor=pale_blue); c2.font = Font(size=16, bold=True, color=navy)
        c2.alignment = Alignment(horizontal="center")
        c1.border = c2.border = Border(left=thin, right=thin, top=thin, bottom=thin)

    ws["A10"] = "収録シート"
    ws["A10"].fill = header_fill; ws["A10"].font = header_font
    for r, name in enumerate(frames.keys(), start=11):
        ws.cell(r, 1, name)
        ws.cell(r, 1).hyperlink = f"#'{name}'!A1"
        ws.cell(r, 1).style = "Hyperlink"
        ws.cell(r, 2, f"{len(frames[name]):,} 件")

    # ステータス件数表とグラフ
    status_column = "状態" if "状態" in procurements else "ステータス"
    if not procurements.empty and status_column in procurements:
        counts = procurements[status_column].fillna("(空欄)").value_counts()
        ws["H2"] = "手配ステータス"
        ws["I2"] = "件数"
        for cell in ws[2][7:9]:
            cell.fill = header_fill; cell.font = header_font
        for r, (status, count) in enumerate(counts.items(), start=3):
            ws.cell(r, 8, status); ws.cell(r, 9, int(count))
        chart = BarChart()
        chart.type = "col"
        chart.style = 10
        chart.title = "手配ステータス件数"
        chart.y_axis.title = "件数"
        data = Reference(ws, min_col=9, min_row=2, max_row=2 + len(counts))
        cats = Reference(ws, min_col=8, min_row=3, max_row=2 + len(counts))
        chart.add_data(data, titles_from_data=True)
        chart.set_categories(cats)
        chart.height = 7.5
        chart.width = 12
        ws.add_chart(chart, "H10")

    ws.column_dimensions["A"].width = 22
    for col in range(2, 7): ws.column_dimensions[get_column_letter(col)].width = 18
    ws.column_dimensions["H"].width = 18; ws.column_dimensions["I"].width = 12

    # 一覧シート
    for table_index, (sheet_name, df) in enumerate(frames.items(), start=1):
        ws = wb[sheet_name]
        ws.sheet_view.showGridLines = False
        ws.freeze_panes = "A2"
        # Excelテーブルは独自のフィルターを持つ。同じ範囲に
        # シートのフィルターを重複設定しない。空一覧のみ通常フィルター。
        if df.empty and len(df.columns) > 0:
            ws.auto_filter.ref = ws.dimensions
        if ws.max_column > 0:
            for cell in ws[1]:
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
                cell.border = Border(left=thin, right=thin, top=thin, bottom=thin)
            ws.row_dimensions[1].height = 28
        if len(df) > 0 and ws.max_column > 0:
            ref = f"A1:{get_column_letter(ws.max_column)}{ws.max_row}"
            tab = Table(displayName=_safe_table_name(table_index), ref=ref)
            tab.tableStyleInfo = TableStyleInfo(
                name="TableStyleMedium2", showFirstColumn=False, showLastColumn=False,
                showRowStripes=True, showColumnStripes=False
            )
            ws.add_table(tab)
        for col_idx, column_name in enumerate(df.columns, start=1):
            values = [str(column_name)] + ["" if pd.isna(v) else str(v) for v in df[column_name].head(300)]
            max_len = max((len(v) for v in values), default=8)
            width = min(max(max_len + 2, 10), 34)
            ws.column_dimensions[get_column_letter(col_idx)].width = width
            if column_name in EXCEL_DATE_COLUMNS:
                for row_idx in range(2, ws.max_row + 1):
                    ws.cell(row_idx, col_idx).number_format = "yyyy/mm/dd"
            if column_name in {"備考", "工程備考", "マスタ備考"}:
                ws.column_dimensions[get_column_letter(col_idx)].width = 34
        for row in ws.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(vertical="top", wrap_text=False)
                cell.border = Border(bottom=thin)
        headers = {cell.value: cell.column for cell in ws[1]}
        if ("判定" in headers or "納期判定" in headers) and ws.max_row >= 2:
            col = get_column_letter(headers.get("判定", headers.get("納期判定")))
            rng = f"{col}2:{col}{ws.max_row}"
            ws.conditional_formatting.add(rng, FormulaRule(formula=[f'{col}2="納期超過"'], fill=PatternFill("solid", fgColor="F4CCCC")))
            ws.conditional_formatting.add(rng, FormulaRule(formula=[f'{col}2="未手配"'], fill=PatternFill("solid", fgColor="FCE5CD")))
            ws.conditional_formatting.add(rng, FormulaRule(formula=[f'{col}2="計画目標超過"'], fill=PatternFill("solid", fgColor="FFF2CC")))
        for percent_header in ("進捗率","手配進捗率"):
            if percent_header in headers:
                for row_idx in range(2, ws.max_row + 1):
                    ws.cell(row_idx, headers[percent_header]).number_format = '0"%"'


def export_excel_snapshot(parent: QWidget, db: "Database") -> None:
    settings = _load_app_settings()
    initial = settings.get("excel_export_folder") or str(APP_DIR)
    folder = QFileDialog.getExistingDirectory(parent, "Excel共有ファイルの出力先を選択", initial)
    if not folder:
        return

    exported_at = datetime.now()
    filename = f"生産管理_{exported_at.strftime('%Y%m%d_%H%M%S')}.xlsx"
    destination = Path(folder) / filename
    suffix = 1
    while destination.exists():
        destination = Path(folder) / f"生産管理_{exported_at.strftime('%Y%m%d_%H%M%S')}_{suffix}.xlsx"
        suffix += 1

    work_dir = DATA_DIR / "excel_export_work"
    work_dir.mkdir(parents=True, exist_ok=True)
    temp_path = work_dir / destination.name

    try:
        frames = _prepare_excel_frames(db)
        # 日付はExcelの日付型で出力する。
        for df in frames.values():
            for column in set(df.columns).intersection(EXCEL_DATE_COLUMNS):
                df[column] = pd.to_datetime(df[column], errors="coerce")

        with pd.ExcelWriter(temp_path, engine="openpyxl", datetime_format="yyyy/mm/dd") as writer:
            pd.DataFrame().to_excel(writer, sheet_name="サマリー", index=False)
            for sheet_name, df in frames.items():
                df.to_excel(writer, sheet_name=sheet_name[:31], index=False)
            _style_export_workbook(writer, frames, exported_at)

        # 共有フォルダには完成済みファイルだけをコピーする。
        shutil.copy2(temp_path, destination)
        temp_path.unlink(missing_ok=True)
        settings["excel_export_folder"] = str(Path(folder))
        _save_app_settings(settings)
        QMessageBox.information(
            parent,
            "Excel共有出力完了",
            f"参照用Excelを出力しました。\n\n{destination}\n\n"
            "タイムスタンプ付きの新規ファイルとして保存しています。",
        )
    except Exception as exc:
        QMessageBox.critical(
            parent,
            "Excel共有出力エラー",
            f"Excelファイルを出力できませんでした。\n\n{exc}\n\n"
            f"作業用ファイルが残っている場合: {temp_path}",
        )


class Database:
    def __init__(self, path: Path):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        is_new_database = not path.exists()
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.create_schema()
        # 一括クリア後の再起動でサンプルデータが復活しないよう、初回作成時だけ投入する。
        if is_new_database:
            self.seed_sample_data()

    def create_schema(self) -> None:
        self.conn.executescript(
            """
            PRAGMA foreign_keys = ON;

            CREATE TABLE IF NOT EXISTS import_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                imported_at TEXT NOT NULL,
                source_file TEXT NOT NULL,
                row_count INTEGER NOT NULL,
                notes TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS archive_batches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scope TEXT NOT NULL,
                label TEXT NOT NULL,
                archived_at TEXT NOT NULL,
                record_count INTEGER NOT NULL DEFAULT 0,
                payload_json TEXT NOT NULL,
                restored_at TEXT
            );
            """
        )
        self.conn.commit()
        self.migrate_phase1_schema()
        self.ensure_order_delivery_user_column()
        self.ensure_assembly_finish_column()
        ensure_procurement_plan_column(self.conn)
        from procurement_schedule import ensure_procurement_instruction_columns
        ensure_procurement_instruction_columns(self.conn)
        ensure_assembly_master_tables(self.conn)  # 機種別組立工程マスタ（既存工程と独立）
        ensure_calendar_tables(self.conn)
        ensure_candidate_settings(self.conn)
        ensure_bulk_orders(self.conn)
        ensure_assembly_plan_links(self.conn)
        from assembly_supply_actuals import ensure_assembly_supply_actuals
        ensure_assembly_supply_actuals(self.conn)
        # 工程実績・納品後の管理は手配ステータスと独立した追加表に保存する。
        create_tables(self.conn)
        # 製番から独立したMES製作指示（既存の部品・手配・加工実績は変更しない）。
        create_work_order_tables(self.conn)
        create_work_order_operation_tables(self.conn)
        ensure_plan_columns(self.conn)
        create_work_order_quantity_tables(self.conn)
        create_work_order_handoff_tables(self.conn)
        create_work_order_delivery_tables(self.conn)
        from additional_procurement_schema import ensure_additional_procurement_schema
        ensure_additional_procurement_schema(self.conn)
        from work_order_sources import ensure_work_order_sources
        ensure_work_order_sources(self.conn)
        from work_order_issue import ensure_issue_schema
        ensure_issue_schema(self.conn)
        from bulk_allocation import ensure_allocation_schema
        ensure_allocation_schema(self.conn)
        from bulk_issue import ensure_bulk_issue_schema
        ensure_bulk_issue_schema(self.conn)
        from assembly_completion import ensure_completion_history
        ensure_completion_history(self.conn)
        from item_master import ensure_item_master
        ensure_item_master(self.conn)

    def ensure_assembly_finish_column(self) -> None:
        columns = {row[1] for row in self.conn.execute("PRAGMA table_info(production_orders)")}
        if "assembly_finish_date" not in columns:
            self.conn.execute("ALTER TABLE production_orders ADD COLUMN assembly_finish_date TEXT")
            self.conn.commit()

    def ensure_order_delivery_user_column(self) -> None:
        """既存DBへ納入先ユーザー列を安全に追加する。"""
        columns = {row[1] for row in self.conn.execute("PRAGMA table_info(production_orders)")}
        if "delivery_user" not in columns:
            self.conn.execute(
                "ALTER TABLE production_orders ADD COLUMN delivery_user TEXT NOT NULL DEFAULT ''"
            )
            self.conn.commit()

    def migrate_phase1_schema(self) -> None:
        """Ver.1.0α Phase 1: 生産計画→部品→手配の三階層へ移行する。"""
        tables = {
            row[0] for row in self.conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }

        # 初回作成
        if "production_orders" not in tables:
            self._create_phase1_tables()
            return

        order_sql_row = self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='production_orders'"
        ).fetchone()
        order_sql = (order_sql_row[0] or "") if order_sql_row else ""
        needs_order_migration = "UNIQUE(production_no, assembly_process)" not in order_sql.replace("\n", " ")
        needs_part_migration = "parts" not in tables or "procurements" not in tables

        if not needs_order_migration and not needs_part_migration:
            self._create_phase1_tables()
            return

        self.conn.execute("PRAGMA foreign_keys = OFF")
        try:
            self.conn.execute("BEGIN")

            # 旧テーブル名を一時退避
            if "bom_items" in tables:
                self.conn.execute("ALTER TABLE bom_items RENAME TO bom_items_phase1_old")
            if needs_order_migration:
                self.conn.execute("ALTER TABLE production_orders RENAME TO production_orders_phase1_old")

            self._create_phase1_tables(commit=False)

            if needs_order_migration:
                self.conn.execute(
                    """
                    INSERT INTO production_orders (
                        id, series, production_no, delivery_user, due_date, assembly_process,
                        parts_completion_date, parts_issue_start_date, parts_issue_end_date,
                        assembly_start_date, witness_date, shipping_date,
                        priority, state, notes, created_at, updated_at
                    )
                    SELECT id, series, production_no, '', due_date,
                           COALESCE(NULLIF(assembly_process, ''), 'No.1'),
                           parts_completion_date, parts_issue_start_date, parts_issue_end_date,
                           assembly_start_date, witness_date, shipping_date,
                           priority, state, notes, created_at, updated_at
                    FROM production_orders_phase1_old
                    """
                )

            # 旧BOMの1行を、部品1件＋初期手配1件として移行
            old_exists = self.conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='bom_items_phase1_old'"
            ).fetchone()
            if old_exists:
                now = datetime.now().isoformat(timespec="seconds")
                old_rows = self.conn.execute("SELECT * FROM bom_items_phase1_old").fetchall()
                for row in old_rows:
                    order = self.conn.execute(
                        "SELECT id FROM production_orders WHERE production_no=? AND assembly_process=?",
                        (row["production_no"], row["assembly_process"] or "No.1"),
                    ).fetchone()
                    if not order:
                        continue
                    cur = self.conn.execute(
                        """
                        INSERT OR IGNORE INTO parts (
                            production_order_id, part_no, part_name, quantity,
                            drawing_no, material, notes, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, '', '', '', ?, ?)
                        """,
                        (order["id"], row["part_no"], row["part_name"],
                         int(round(row["quantity"] or 1)), now, now),
                    )
                    part = self.conn.execute(
                        "SELECT id FROM parts WHERE production_order_id=? AND part_no=?",
                        (order["id"], row["part_no"]),
                    ).fetchone()
                    if part:
                        self.conn.execute(
                            """
                            INSERT INTO procurements (
                                part_id, process_order, procurement_type, processing_details,
                                vendor, due_date, issue_date, status, notes, created_at, updated_at
                            ) VALUES (?, 10, '加工', '従来手配', ?, ?, ?, ?, '', ?, ?)
                            """,
                            (part["id"], row["vendor"], row["due_date"], row["issue_date"],
                             row["status"], now, now),
                        )

            for table in ("bom_items_phase1_old", "production_orders_phase1_old"):
                if self.conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
                ).fetchone():
                    self.conn.execute(f"DROP TABLE {table}")

            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        finally:
            self.conn.execute("PRAGMA foreign_keys = ON")

    def _create_phase1_tables(self, commit: bool = True) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS production_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                series TEXT NOT NULL,
                production_no TEXT NOT NULL,
                delivery_user TEXT NOT NULL DEFAULT '',
                due_date TEXT,
                assembly_process TEXT NOT NULL DEFAULT 'No.1',
                parts_completion_date TEXT,
                parts_issue_start_date TEXT,
                parts_issue_end_date TEXT,
                assembly_start_date TEXT,
                assembly_finish_date TEXT,
                witness_date TEXT,
                shipping_date TEXT,
                priority INTEGER NOT NULL DEFAULT 3,
                state TEXT NOT NULL DEFAULT '計画',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(production_no, assembly_process)
            );

            CREATE TABLE IF NOT EXISTS parts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                production_order_id INTEGER NOT NULL,
                part_no TEXT NOT NULL,
                part_name TEXT NOT NULL DEFAULT '',
                quantity INTEGER NOT NULL DEFAULT 1 CHECK(quantity >= 0),
                drawing_no TEXT NOT NULL DEFAULT '',
                material TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(production_order_id, part_no),
                FOREIGN KEY(production_order_id)
                    REFERENCES production_orders(id)
                    ON UPDATE CASCADE ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS procurements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                part_id INTEGER NOT NULL,
                process_order INTEGER NOT NULL DEFAULT 10,
                procurement_type TEXT NOT NULL DEFAULT '加工',
                processing_details TEXT NOT NULL DEFAULT '',
                vendor TEXT NOT NULL DEFAULT '',
                due_date TEXT,
                issue_date TEXT,
                actual_received_date TEXT,
                status TEXT NOT NULL DEFAULT '未手配',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(part_id, process_order),
                FOREIGN KEY(part_id)
                    REFERENCES parts(id)
                    ON UPDATE CASCADE ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_orders_prod_process
                ON production_orders(production_no, assembly_process);
            CREATE INDEX IF NOT EXISTS idx_parts_order
                ON parts(production_order_id);
            CREATE INDEX IF NOT EXISTS idx_procurements_part_order
                ON procurements(part_id, process_order);
            CREATE INDEX IF NOT EXISTS idx_procurements_due
                ON procurements(due_date, status);

            CREATE TABLE IF NOT EXISTS route_masters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                part_no TEXT NOT NULL,
                route_name TEXT NOT NULL DEFAULT '標準工程',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(part_no, route_name)
            );

            CREATE TABLE IF NOT EXISTS route_master_steps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                route_master_id INTEGER NOT NULL,
                process_order INTEGER NOT NULL DEFAULT 10,
                procurement_type TEXT NOT NULL DEFAULT '加工',
                processing_details TEXT NOT NULL DEFAULT '',
                vendor TEXT NOT NULL DEFAULT '',
                lead_time_days INTEGER NOT NULL DEFAULT 0 CHECK(lead_time_days >= 0),
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(route_master_id, process_order),
                FOREIGN KEY(route_master_id)
                    REFERENCES route_masters(id)
                    ON UPDATE CASCADE ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_route_master_part
                ON route_masters(part_no, route_name);
            CREATE INDEX IF NOT EXISTS idx_route_steps_order
                ON route_master_steps(route_master_id, process_order);

            CREATE TABLE IF NOT EXISTS vendor_masters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                vendor_code TEXT NOT NULL COLLATE NOCASE UNIQUE,
                vendor_name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS choice_masters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category TEXT NOT NULL,
                value TEXT NOT NULL COLLATE NOCASE,
                sort_order INTEGER NOT NULL DEFAULT 100,
                progress_percent INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(category, value)
            );
            CREATE INDEX IF NOT EXISTS idx_choice_masters_category ON choice_masters(category, sort_order, value);
            """
        )
        from vendor_classification import ensure_vendor_classification
        ensure_vendor_classification(self.conn)
        self._seed_editable_masters()
        if commit:
            self.conn.commit()

    def _seed_editable_masters(self) -> None:
        now=datetime.now().isoformat(timespec="seconds")
        for category,sql in {
            "processing_details":"SELECT DISTINCT processing_details FROM procurements WHERE TRIM(processing_details)<>''",
            "procurement_type":"SELECT DISTINCT procurement_type FROM procurements WHERE TRIM(procurement_type)<>''",
            "status":"SELECT DISTINCT status FROM procurements WHERE TRIM(status)<>''",
        }.items():
            for row in self.conn.execute(sql):self.conn.execute("INSERT OR IGNORE INTO choice_masters(category,value,sort_order,progress_percent,created_at,updated_at) VALUES(?,?,100,NULL,?,?)",(category,row[0],now,now))
        from common_progress_master import seed_standard_choices
        seed_standard_choices(self.conn,now)
        # 発注先・作業区は利用者の明示登録のみ。旧データは保持する。

    def seed_sample_data(self) -> None:
        count = self.conn.execute("SELECT COUNT(*) FROM production_orders").fetchone()[0]
        if count:
            return
        today = datetime.now().isoformat(timespec="seconds")
        rows = [
            ("SeriesA", "1001", "東都工業", "2026-08-25", "No.1", "2026-08-10", "2026-08-11", "2026-08-13", "2026-08-14", "2026-08-20", "2026-08-24", 2, "進行中", ""),
            ("SeriesA", "1002", "北星製作所", "2026-09-05", "No.1", "2026-08-20", "2026-08-21", "2026-08-24", "2026-08-25", "2026-09-01", "2026-09-04", 3, "計画", ""),
            ("SeriesA", "1003", "東都工業", "2026-09-18", "No.1", "2026-09-01", "2026-09-02", "2026-09-04", "2026-09-07", "2026-09-14", "2026-09-17", 3, "計画", ""),
            ("SeriesB", "2001", "中央機械", "2026-08-20", "No.1", "2026-08-06", "2026-08-07", "2026-08-09", "2026-08-10", "2026-08-17", "2026-08-19", 1, "進行中", ""),
            ("SeriesB", "2002", "西日本設備", "2026-09-10", "No.1", "2026-08-25", "2026-08-26", "2026-08-28", "2026-08-31", "2026-09-07", "2026-09-09", 3, "計画", ""),
            ("SeriesB", "2003", "中央機械", "2026-09-25", "No.1", "2026-09-09", "2026-09-10", "2026-09-12", "2026-09-14", "2026-09-21", "2026-09-24", 3, "計画", ""),
        ]
        self.conn.executemany(
            """
            INSERT INTO production_orders (
                series, production_no, delivery_user, due_date, assembly_process,
                parts_completion_date, parts_issue_start_date, parts_issue_end_date,
                assembly_start_date, witness_date, shipping_date,
                priority, state, notes, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [r + (today, today) for r in rows],
        )
        self.conn.commit()

    ARCHIVE_SCOPES = {
        "orders": "生産計画（部品・手配を含む）",
        "parts": "部品表（配下の手配を含む）",
        "procurements": "手配",
        "route_masters": "加工工程マスタ",
        "vendors": "発注先マスタ",
        "processing_details": "加工内容マスタ",
        "procurement_type": "手配区分マスタ",
        "status": "ステータスマスタ",
        "person": "人物マスタ",
    }

    def _rows_as_dicts(self, sql: str, params: tuple = ()) -> list[dict]:
        return [dict(row) for row in self.conn.execute(sql, params).fetchall()]

    def snapshot_scope(self, scope: str) -> dict[str, list[dict]]:
        if scope == "orders":
            return {
                "production_orders": self._rows_as_dicts("SELECT * FROM production_orders ORDER BY id"),
                "parts": self._rows_as_dicts("SELECT * FROM parts ORDER BY id"),
                "procurements": self._rows_as_dicts("SELECT * FROM procurements ORDER BY id"),
            }
        if scope == "parts":
            return {
                "parts": self._rows_as_dicts("SELECT * FROM parts ORDER BY id"),
                "procurements": self._rows_as_dicts("SELECT * FROM procurements ORDER BY id"),
            }
        if scope == "procurements":
            return {"procurements": self._rows_as_dicts("SELECT * FROM procurements ORDER BY id")}
        if scope == "route_masters":
            return {
                "route_masters": self._rows_as_dicts("SELECT * FROM route_masters ORDER BY id"),
                "route_master_steps": self._rows_as_dicts("SELECT * FROM route_master_steps ORDER BY id"),
            }
        if scope == "vendors":
            return {"vendor_masters": self._rows_as_dicts("SELECT * FROM vendor_masters ORDER BY id")}
        if scope in {"processing_details", "procurement_type", "status", "person"}:
            return {
                "choice_masters": self._rows_as_dicts(
                    "SELECT * FROM choice_masters WHERE category=? ORDER BY id", (scope,)
                )
            }
        raise ValueError(f"未対応の対象です: {scope}")

    @staticmethod
    def snapshot_count(payload: dict[str, list[dict]]) -> int:
        return sum(len(rows) for rows in payload.values())

    def clear_scope(self, scope: str) -> int:
        from work_order_issue import guard_archive_scope
        guard_archive_scope(self.conn, scope)
        if scope in ("status","procurement_type"):
            raise ValueError("標準業務ルールを含むため、一括置換・クリアはできません。")
        if scope == "procurements":
            from procurement_cleanup import clear_all_procurement
            return clear_all_procurement(self.conn)
        payload = self.snapshot_scope(scope)
        count = self.snapshot_count(payload)
        with self.conn:
            if scope == "orders":
                self.conn.execute("DELETE FROM production_orders")
            elif scope == "parts":
                self.conn.execute("DELETE FROM parts")
            elif scope == "procurements":
                self.conn.execute("DELETE FROM procurements")
            elif scope == "route_masters":
                self.conn.execute("DELETE FROM route_masters")
            elif scope == "vendors":
                self.conn.execute("DELETE FROM vendor_masters")
            elif scope in {"processing_details", "procurement_type", "status", "person"}:
                self.conn.execute("DELETE FROM choice_masters WHERE category=?", (scope,))
            else:
                raise ValueError(f"未対応の対象です: {scope}")
        return count

    def archive_scope(self, scope: str, label: str = "") -> tuple[int, int]:
        from work_order_issue import guard_archive_scope
        guard_archive_scope(self.conn, scope)
        if scope in ("status","procurement_type"):
            raise ValueError("標準業務ルールを含むため、一括置換・クリアはできません。")
        payload = self.snapshot_scope(scope)
        count = self.snapshot_count(payload)
        if count == 0:
            return 0, 0
        now = datetime.now().isoformat(timespec="seconds")
        display = self.ARCHIVE_SCOPES.get(scope, scope)
        with self.conn:
            cur = self.conn.execute(
                """
                INSERT INTO archive_batches(scope,label,archived_at,record_count,payload_json)
                VALUES(?,?,?,?,?)
                """,
                (scope, label.strip() or display, now, count,
                 json.dumps(payload, ensure_ascii=False, separators=(",", ":"))),
            )
            archive_id = int(cur.lastrowid)
            # スナップショット保存後に対象を空にする。
            if scope == "orders": self.conn.execute("DELETE FROM production_orders")
            elif scope == "parts": self.conn.execute("DELETE FROM parts")
            elif scope == "procurements": self.conn.execute("DELETE FROM procurements")
            elif scope == "route_masters": self.conn.execute("DELETE FROM route_masters")
            elif scope == "vendors": self.conn.execute("DELETE FROM vendor_masters")
            elif scope in {"processing_details", "procurement_type", "status", "person"}:
                self.conn.execute("DELETE FROM choice_masters WHERE category=?", (scope,))
        return archive_id, count

    def list_archives(self, scope: str | None = None) -> list[sqlite3.Row]:
        if scope:
            return self.conn.execute(
                "SELECT * FROM archive_batches WHERE scope=? ORDER BY id DESC", (scope,)
            ).fetchall()
        return self.conn.execute("SELECT * FROM archive_batches ORDER BY id DESC").fetchall()

    def _insert_snapshot_rows(self, table: str, rows: list[dict]) -> None:
        if not rows:
            return
        columns = list(rows[0].keys())
        placeholders = ",".join("?" for _ in columns)
        sql = f"INSERT INTO {table} ({','.join(columns)}) VALUES ({placeholders})"
        self.conn.executemany(sql, [tuple(row.get(c) for c in columns) for row in rows])

    def restore_archive(self, archive_id: int) -> tuple[str, int]:
        archive = self.conn.execute("SELECT * FROM archive_batches WHERE id=?", (archive_id,)).fetchone()
        if not archive:
            raise ValueError("指定されたアーカイブが見つかりません。")
        scope = archive["scope"]
        from work_order_issue import guard_archive_scope
        guard_archive_scope(self.conn, scope)
        if scope in ("status","procurement_type"):
            raise ValueError("標準業務ルールを含むため、一括置換・クリアはできません。")
        payload = json.loads(archive["payload_json"])
        # 復帰は対象範囲をアーカイブ時点の内容へ置換する。IDと親子関係も復元する。
        self.conn.execute("PRAGMA foreign_keys = OFF")
        try:
            self.conn.execute("BEGIN")
            if scope == "orders":
                self.conn.execute("DELETE FROM procurements")
                self.conn.execute("DELETE FROM parts")
                self.conn.execute("DELETE FROM production_orders")
                self._insert_snapshot_rows("production_orders", payload.get("production_orders", []))
                self._insert_snapshot_rows("parts", payload.get("parts", []))
                self._insert_snapshot_rows("procurements", payload.get("procurements", []))
            elif scope == "parts":
                self.conn.execute("DELETE FROM procurements")
                self.conn.execute("DELETE FROM parts")
                self._insert_snapshot_rows("parts", payload.get("parts", []))
                self._insert_snapshot_rows("procurements", payload.get("procurements", []))
            elif scope == "procurements":
                self.conn.execute("DELETE FROM procurements")
                self._insert_snapshot_rows("procurements", payload.get("procurements", []))
            elif scope == "route_masters":
                self.conn.execute("DELETE FROM route_master_steps")
                self.conn.execute("DELETE FROM route_masters")
                self._insert_snapshot_rows("route_masters", payload.get("route_masters", []))
                self._insert_snapshot_rows("route_master_steps", payload.get("route_master_steps", []))
            elif scope == "vendors":
                self.conn.execute("DELETE FROM vendor_masters")
                self._insert_snapshot_rows("vendor_masters", payload.get("vendor_masters", []))
            elif scope in {"processing_details", "procurement_type", "status", "person"}:
                self.conn.execute("DELETE FROM choice_masters WHERE category=?", (scope,))
                self._insert_snapshot_rows("choice_masters", payload.get("choice_masters", []))
            else:
                raise ValueError(f"未対応の対象です: {scope}")
            self.conn.execute(
                "UPDATE archive_batches SET restored_at=? WHERE id=?",
                (datetime.now().isoformat(timespec="seconds"), archive_id),
            )
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        finally:
            self.conn.execute("PRAGMA foreign_keys = ON")
        return scope, int(archive["record_count"])

    def list_orders(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            """
            SELECT p.*,
                COUNT(DISTINCT pt.id) AS part_count,
                SUM(CASE WHEN pr.status='未手配' THEN 1 ELSE 0 END) AS unarranged_count,
                SUM(CASE WHEN pr.status='出庫済' THEN 1 ELSE 0 END) AS issued_count,
                SUM(CASE
                    WHEN pr.due_date IS NOT NULL
                     AND p.parts_completion_date IS NOT NULL
                     AND pr.due_date > p.parts_completion_date
                    THEN 1 ELSE 0 END) AS late_part_count
            FROM production_orders p
            LEFT JOIN parts pt ON pt.production_order_id = p.id
            LEFT JOIN procurements pr ON pr.part_id = pt.id
            GROUP BY p.id
            ORDER BY p.due_date, p.production_no, p.assembly_process
            """
        ).fetchall()

    def get_order(self, order_id: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM production_orders WHERE id=?", (order_id,)
        ).fetchone()

    def save_order(self, data: dict[str, Any], order_id: int | None = None, *, preserve_state: bool = False) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        fields = [
            "series", "production_no", "delivery_user", "due_date", "assembly_process",
            "parts_completion_date", "parts_issue_start_date", "parts_issue_end_date",
            "assembly_start_date", "assembly_finish_date", "witness_date", "shipping_date",
            "priority", "state", "notes"
        ]
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            existing = self.conn.execute("SELECT * FROM production_orders WHERE id=?", (order_id,)).fetchone() if order_id is not None else None
            if order_id is not None and existing is None:
                raise ValueError("生産計画が見つかりません。")
            if preserve_state and existing is not None:
                data = {**data, "state": existing["state"]}
            from assembly_completion import guard_plan_state
            guard_plan_state(self.conn, existing["state"] if existing is not None else None, data["state"])
            from order_identity import validate_identity
            validate_identity(self.conn, existing, {**data, '_updated_at': now})
            master = next((m for m in self.conn.execute("SELECT id FROM assembly_process_masters WHERE series=?", (data['series'],)) if format_assembly_master_id(m['id']) == data['assembly_process']), None)
            if order_id is None:
                sql = f"""
                    INSERT INTO production_orders ({",".join(fields)}, created_at, updated_at)
                    VALUES ({",".join(["?"] * len(fields))}, ?, ?)
                """
                cur = self.conn.execute(sql, [data[f] for f in fields] + [now, now])
                if master is not None:
                    self.conn.execute("INSERT INTO assembly_plan_master_links VALUES (?,?,?)", (cur.lastrowid, master["id"], now))
            else:
                assignments = ",".join(f"{f}=?" for f in fields)
                self.conn.execute(
                    f"UPDATE production_orders SET {assignments}, updated_at=? WHERE id=?",
                    [data[f] for f in fields] + [now, order_id],
                )
                if master is not None and any(existing[k] != data[k] for k in ("series", "assembly_process")):
                    self.conn.execute("INSERT INTO assembly_plan_master_links VALUES (?,?,?)", (order_id, master["id"], now))

    def upsert_order_rows(
        self, rows: list[dict[str, Any]], source_file: str
    ) -> tuple[int, int, list[str]]:
        now = datetime.now().isoformat(timespec="seconds")
        added = 0
        updated = 0
        errors: list[str] = []
        date_fields = [
            "due_date", "parts_completion_date", "parts_issue_start_date",
            "parts_issue_end_date", "assembly_start_date", "witness_date",
            "shipping_date",
        ]
        for i, row in enumerate(rows, start=1):
            series = str(row.get("series") or "").strip()
            production_no = str(row.get("production_no") or "").strip()
            if not series or not production_no:
                errors.append(f"{i}行目: 製品シリーズまたは製番が空です")
                continue

            priority_value = row.get("priority")
            try:
                priority = int(float(priority_value)) if priority_value not in (None, "") else 3
            except (TypeError, ValueError):
                errors.append(f"{i}行目: 優先度を数値として解釈できないため3を使用しました")
                priority = 3
            if priority < 1 or priority > 5:
                errors.append(f"{i}行目: 優先度が範囲外のため1～5に補正しました")
                priority = min(5, max(1, priority))

            state = str(row.get("state") or "計画").strip()
            if state not in ORDER_STATES:
                errors.append(f"{i}行目: 状態 '{state}' は未定義のため新規行は「計画」、既存行は現在の状態を維持しました")
                state = "計画"

            values = {
                "series": series,
                "production_no": production_no,
                "delivery_user": str(row.get("delivery_user") or "").strip(),
                "assembly_process": str(row.get("assembly_process") or "").strip(),
                "priority": priority,
                "state": state,
                "notes": str(row.get("notes") or "").strip(),
            }
            for field in date_fields:
                raw_value = row.get(field)
                parsed = parse_date(raw_value)
                if raw_value not in (None, "") and parsed is None:
                    errors.append(f"{i}行目: {field} の日付を解釈できないため未設定にしました")
                values[field] = parsed

            finish_supplied = "assembly_finish_date" in row
            finish_raw = row.get("assembly_finish_date")
            finish_value = parse_date(finish_raw)
            if finish_raw not in (None, "") and finish_value is None:
                errors.append(f"{i}行目: 組立完了予定日が不正のため既存値を維持しました")
                finish_supplied = False
            exists = self.conn.execute(
                "SELECT state FROM production_orders WHERE production_no=? AND assembly_process=?",
                (production_no, values["assembly_process"] or "No.1"),
            ).fetchone()
            try:
                from assembly_completion import guard_plan_state
                if exists is None or str(row.get("state") or "").strip() in ORDER_STATES:
                    guard_plan_state(self.conn, exists[0] if exists else None, values["state"])
            except ValueError as exc:
                errors.append(f"{i}行目: {exc}")
                continue
            try:
                self.conn.execute(
                    """
                    INSERT INTO production_orders (
                        series, production_no, delivery_user, due_date, assembly_process,
                        parts_completion_date, parts_issue_start_date, parts_issue_end_date,
                        assembly_start_date, witness_date, shipping_date,
                        priority, state, notes, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(production_no, assembly_process) DO UPDATE SET
                        series=excluded.series,
                        delivery_user=excluded.delivery_user,
                        due_date=excluded.due_date,
                        assembly_process=excluded.assembly_process,
                        parts_completion_date=excluded.parts_completion_date,
                        parts_issue_start_date=excluded.parts_issue_start_date,
                        parts_issue_end_date=excluded.parts_issue_end_date,
                        assembly_start_date=excluded.assembly_start_date,
                        witness_date=excluded.witness_date,
                        shipping_date=excluded.shipping_date,
                        priority=excluded.priority,
                        state=CASE WHEN ? THEN excluded.state ELSE production_orders.state END,
                        notes=excluded.notes,
                        updated_at=excluded.updated_at
                    """,
                    (
                        values["series"], values["production_no"], values["delivery_user"], values["due_date"],
                        values["assembly_process"], values["parts_completion_date"],
                        values["parts_issue_start_date"], values["parts_issue_end_date"],
                        values["assembly_start_date"], values["witness_date"],
                        values["shipping_date"], values["priority"], values["state"],
                        values["notes"], now, now,
                        str(row.get("state") or "").strip() in ORDER_STATES,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                errors.append(f"{i}行目: {exc}")
                continue
            if finish_supplied:
                self.conn.execute("UPDATE production_orders SET assembly_finish_date=? WHERE production_no=? AND assembly_process=?",
                                  (finish_value, production_no, values["assembly_process"]))
            if exists:
                updated += 1
            else:
                added += 1

        self.conn.execute(
            "INSERT INTO import_history(imported_at, source_file, row_count, notes) VALUES (?, ?, ?, ?)",
            (now, source_file, added + updated, "生産計画取り込み\n" + "\n".join(errors[:20])),
        )
        self.conn.commit()
        return added, updated, errors

    def delete_order(self, order_id: int) -> None:
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            for (part_id,) in self.conn.execute("SELECT id FROM parts WHERE production_order_id=?", (order_id,)):
                check_part_progress_for_removal(self.conn, part_id)
                if bulk := active_bulk_number(self.conn, part_id):
                    raise ProcurementConflict(f"まとめ手配 {bulk} の構成元です。計画取消・構成編集を確認してください。")
            self.conn.execute("DELETE FROM production_orders WHERE id=?", (order_id,))

    def list_bom(self, production_no: str | None = None) -> list[sqlite3.Row]:
        # Phase 1の互換表示: 各部品について工程順が最も若い手配を一覧へ表示する。
        sql = """
            SELECT pt.id,
                   po.production_no,
                   po.assembly_process,
                   pt.part_no,
                   pt.part_name,
                   pt.quantity,
                   COALESCE(pr.vendor, '') AS vendor,
                   pr.due_date,
                   pr.issue_date,
                   COALESCE(pr.status, '未手配') AS status,
                   po.parts_completion_date AS target_completion_date,
                   po.parts_issue_start_date AS target_issue_start_date,
                   CASE
                       WHEN pr.id IS NULL THEN '手配未登録'
                       WHEN pr.due_date IS NULL THEN '納期未設定'
                       WHEN po.parts_completion_date IS NOT NULL
                        AND pr.due_date > po.parts_completion_date THEN '部品集結に遅延'
                       WHEN po.parts_issue_start_date IS NOT NULL
                        AND pr.due_date > po.parts_issue_start_date THEN '出庫開始に遅延'
                       ELSE '正常'
                   END AS due_judgement
            FROM parts pt
            JOIN production_orders po ON po.id = pt.production_order_id
            LEFT JOIN procurements pr ON pr.id = (
                SELECT p2.id FROM procurements p2
                WHERE p2.part_id = pt.id AND p2.is_additional=0
                ORDER BY p2.process_order, p2.id LIMIT 1
            )
        """
        params: tuple[Any, ...] = ()
        if production_no:
            sql += " WHERE po.production_no=?"
            params = (production_no,)
        sql += " ORDER BY po.production_no, po.assembly_process, pt.part_no"
        return self.conn.execute(sql, params).fetchall()

    def upsert_bom_rows(self, rows: list[dict[str, Any]], source_file: str) -> tuple[int, list[str]]:
        return import_bom_rows(self.conn, rows, source_file, normalize_assembly_process, parse_date, STATUSES)

    def list_procurements(self, part_id: int | None = None) -> list[sqlite3.Row]:
        sql = """
            SELECT pr.*, pt.part_no, pt.part_name, pt.quantity,
                   po.production_no, po.assembly_process,
                   po.parts_completion_date AS target_completion_date,
                   po.parts_issue_start_date AS target_issue_start_date
            FROM procurements pr
            JOIN parts pt ON pt.id = pr.part_id
            JOIN production_orders po ON po.id = pt.production_order_id
        """
        params: tuple[Any, ...] = ()
        if part_id is not None:
            sql += " WHERE pr.part_id=?"
            params = (part_id,)
        sql += " ORDER BY po.production_no, po.assembly_process, pt.part_no, pr.is_additional, pr.route_id, pr.process_order, pr.id"
        return self.conn.execute(sql, params).fetchall()


    def list_parts(self, production_no: str | None = None) -> list[sqlite3.Row]:
        sql = """
            SELECT pt.id, po.production_no, po.assembly_process,
                   pt.part_no, pt.part_name, pt.quantity,
                   pt.drawing_no, pt.material, pt.notes,
                   COUNT(pr.id) AS procurement_count,
                   SUM(CASE WHEN pr.status='出庫済' THEN 1 ELSE 0 END) AS completed_count
            FROM parts pt
            JOIN production_orders po ON po.id=pt.production_order_id
            LEFT JOIN procurements pr ON pr.part_id=pt.id
        """
        params: tuple[Any, ...] = ()
        if production_no:
            sql += " WHERE po.production_no=?"
            params = (production_no,)
        sql += " GROUP BY pt.id ORDER BY po.production_no, po.assembly_process, pt.part_no"
        return self.conn.execute(sql, params).fetchall()

    def get_procurement(self, procurement_id: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM procurements WHERE id=?", (procurement_id,)
        ).fetchone()

    def save_procurement(self, data: dict[str, Any], procurement_id: int | None = None, *, sync_tree_start=False, tree_plan_only=False) -> str | None:
        if tree_plan_only and (procurement_id is None or "_admin_rollback" in data):
            raise ProcurementConflict("進捗ツリーでは既存工程の計画情報のみ編集できます。")
        if "_admin_rollback" in data:
            from admin_procurement import rollback_status
            mode = getattr(self, "admin_mode", None)
            if mode is None:
                raise ProcurementConflict("管理者モードが利用できません。")
            expected, target = data["_admin_rollback"]
            rollback_status(self.conn, procurement_id, expected, target, mode=mode, confirmed=True)
            return
        if "status" in data and not tree_plan_only:
            from progress_logistics import canonical_stage
            data = {**data, "status": canonical_stage(data["status"])}
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            previous = self.get_procurement(procurement_id) if procurement_id is not None else None
            if procurement_id is not None and previous is None:
                raise ProcurementConflict("対象の手配工程が存在しません。")
            if tree_plan_only:
                # Reject stale or manipulated dialog data, without changing the raw historical state.
                for field in ("status", "actual_received_date"):
                    if field in data and data[field] != previous[field]:
                        raise ProcurementConflict("進捗ツリーでは状態・実績入荷日を変更できません。最新の状態を確認してください。")
                data = {**data, "status": previous["status"], "actual_received_date": previous["actual_received_date"]}
            if previous is not None and previous["is_additional"]:
                check_additional_progress(data, previous, conn=self.conn)
            else:
                check_individual_progress(self.conn, data, previous)
            if sync_tree_start and not tree_plan_only and previous is not None:
                from supply_work_order_navigation import route_is_linked
                from progress_logistics import is_final_link, canonical_stage
                if (canonical_stage(previous["status"]) != data.get("status") and
                        data.get("status") not in ("未手配", "発注済") and
                        route_is_linked(self.conn, previous["part_id"], previous["route_id"]) and
                        not is_final_link(self.conn, procurement_id)):
                    raise ProcurementConflict("加工途中の工程に物流状態は設定できません。製作指示で工程実績・最終工程の納品と物流状態を更新してください。")
            from progress_logistics import validate_linked_edit
            validate_linked_edit(self.conn, procurement_id, previous["status"] if previous is not None else None,
                                 data.get("status"), mode=getattr(self,"admin_mode",None))
            now = datetime.now().isoformat(timespec="seconds")
            fields = [
                "part_id", "process_order", "procurement_type", "processing_details",
                "vendor", "due_date", "issue_date", "actual_received_date",
                "status", "notes"
            ]
            if "planned_start_date" in data:
                fields.append("planned_start_date")
            fields.extend(f for f in ("requested_due_date", "response_due_date") if f in data)
            if tree_plan_only:
                fields = [f for f in fields if f not in ("status", "actual_received_date")]
            values = [data.get(f) for f in fields]
            if procurement_id is None:
                self.conn.execute(
                    f"INSERT INTO procurements ({','.join(fields)}, created_at, updated_at) "
                    f"VALUES ({','.join(['?'] * len(fields))}, ?, ?)",
                    values + [now, now],
                )
            else:
                assignments = ",".join(f"{f}=?" for f in fields)
                self.conn.execute(
                    f"UPDATE procurements SET {assignments}, updated_at=? WHERE id=?",
                    values + [now, procurement_id],
                )
                if sync_tree_start and not tree_plan_only:
                    from progress_tree_start import sync_start
                    return sync_start(self.conn, previous, self.get_procurement(procurement_id))

    def delete_procurement(self, procurement_id: int) -> None:
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            row = self.get_procurement(procurement_id)
            if row is not None:
                from procurement_cleanup import guard_step_removal
                guard_step_removal(self.conn, row)
            if row is not None and protection_reasons(row):
                raise ProcurementConflict("進行済み手配は削除できません。既存記録を維持します。")
            self.conn.execute("DELETE FROM procurements WHERE id=?", (procurement_id,))

    def part_choices(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            """
            SELECT pt.id, po.production_no, po.assembly_process, pt.part_no, pt.part_name
            FROM parts pt JOIN production_orders po ON po.id=pt.production_order_id
            ORDER BY po.production_no, po.assembly_process, pt.part_no
            """
        ).fetchall()

    def list_vendors(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM vendor_masters ORDER BY vendor_code COLLATE NOCASE, vendor_name COLLATE NOCASE").fetchall()

    def vendor_display_values(self) -> list[str]:
        return [r["vendor_name"] for r in self.list_vendors()]

    def save_vendor(self,vendor_code:str,vendor_name:str,notes:str="",vendor_id:int|None=None,*,owner_kind:str="")->int:
        from vendor_classification import validate_owner_kind
        validate_owner_kind(owner_kind)
        code=vendor_code.strip(); name=vendor_name.strip()
        if not code or not name:raise ValueError("発注先コードと発注先名称は必須です。")
        now=datetime.now().isoformat(timespec="seconds")
        if vendor_id is None:
            cur=self.conn.execute("INSERT INTO vendor_masters(vendor_code,vendor_name,notes,created_at,updated_at,owner_kind) VALUES(?,?,?,?,?,?)",(code,name,notes.strip(),now,now,owner_kind)); vendor_id=cur.lastrowid
        else:self.conn.execute("UPDATE vendor_masters SET vendor_code=?,vendor_name=?,notes=?,updated_at=?,owner_kind=? WHERE id=?",(code,name,notes.strip(),now,owner_kind,vendor_id))
        self.conn.commit(); return int(vendor_id)

    def delete_vendor(self,vendor_id:int)->None:self.conn.execute("DELETE FROM vendor_masters WHERE id=?",(vendor_id,)); self.conn.commit()

    def upsert_vendor_rows(self,rows:list[dict[str,Any]],source_file:str, *, skip_existing=True, skipped=None)->tuple[int,int,list[str]]:
        now=datetime.now().isoformat(timespec="seconds"); added=updated=0; errors=[]
        for i,row in enumerate(rows,start=1):
            code=str(row.get("vendor_code") or "").strip(); name=str(row.get("vendor_name") or "").strip(); notes=str(row.get("notes") or "").strip()
            if not code or not name:errors.append(f"{i}行目: 発注先コードまたは発注先名称が空です"); continue
            by_code=self.conn.execute("SELECT id FROM vendor_masters WHERE vendor_code=? COLLATE NOCASE",(code,)).fetchone(); by_name=self.conn.execute("SELECT id FROM vendor_masters WHERE vendor_name=? COLLATE NOCASE",(name,)).fetchone()
            if skip_existing and (by_code or by_name):
                if skipped is not None: skipped.append(f"{i}行目: {code} / {name}")
                continue
            if by_code and by_name and by_code["id"]!=by_name["id"]:errors.append(f"{i}行目: コード「{code}」と名称「{name}」が別々の既存発注先に一致します"); continue
            target=by_code or by_name
            from vendor_classification import validate_owner_kind
            raw_kind=str(row.get("owner_kind") or "").strip()
            try: owner_kind=validate_owner_kind("" if raw_kind=="未設定" else raw_kind)
            except ValueError as exc: errors.append(f"{i}行目: {exc}"); continue
            if target:self.conn.execute("UPDATE vendor_masters SET vendor_code=?,vendor_name=?,notes=?,updated_at=? WHERE id=?",(code,name,notes,now,target["id"])); updated+=1
            else:self.conn.execute("INSERT INTO vendor_masters(vendor_code,vendor_name,notes,created_at,updated_at) VALUES(?,?,?,?,?)",(code,name,notes,now,now)); added+=1
            if raw_kind: self.conn.execute("UPDATE vendor_masters SET owner_kind=? WHERE vendor_code=?",(owner_kind,code))
        self.conn.execute("INSERT INTO import_history(imported_at,source_file,row_count,notes) VALUES(?,?,?,?)",(now,source_file,added+updated,"発注先マスタ取り込み\n"+"\n".join(errors[:20]))); self.conn.commit(); return added,updated,errors

    def list_choice_master(self,category:str)->list[sqlite3.Row]:return self.conn.execute("SELECT * FROM choice_masters WHERE category=? ORDER BY sort_order,value COLLATE NOCASE",(category,)).fetchall()
    def master_values(self,category:str)->list[str]:
        values = [r["value"] for r in self.list_choice_master(category)]
        if category == "status":
            # Display-only stages are not stored as independent procurement transitions.
            return [v for v in values if v not in ("手配済","着手中","入庫","入庫確認済","入庫済（確認）")]
        return values
    def save_choice_master(self,category:str,value:str,sort_order:int=100,progress_percent:int|None=None,item_id:int|None=None)->int:
        value=value.strip()
        if not value:raise ValueError("名称は必須です。")
        from common_progress_master import STANDARD_STATUSES, STATUS_PROGRESS, PROCUREMENT_TYPES
        protected = PROCUREMENT_TYPES if category == "procurement_type" else (*STANDARD_STATUSES, *STATUS_PROGRESS) if category == "status" else ()
        if category == "status" and value == "着手中": progress_percent = None
        old = self.conn.execute("SELECT value FROM choice_masters WHERE id=?",(item_id,)).fetchone() if item_id is not None else None
        if (old and old[0] in protected) or value in protected:
            if old is None or value != old[0] or (category == "status" and progress_percent != STATUS_PROGRESS.get(value)):
                raise ValueError("標準値は業務ルールにより固定されています。表示順のみ変更できます。")
        now=datetime.now().isoformat(timespec="seconds")
        if item_id is None:
            cur=self.conn.execute("INSERT INTO choice_masters(category,value,sort_order,progress_percent,created_at,updated_at) VALUES(?,?,?,?,?,?)",(category,value,sort_order,progress_percent,now,now)); item_id=cur.lastrowid
        else:self.conn.execute("UPDATE choice_masters SET value=?,sort_order=?,progress_percent=?,updated_at=? WHERE id=?",(value,sort_order,progress_percent,now,item_id))
        self.conn.commit(); return int(item_id)
    def delete_choice_master(self,item_id:int)->None:
        from common_progress_master import STANDARD_STATUSES, STATUS_PROGRESS, PROCUREMENT_TYPES
        row=self.conn.execute("SELECT category,value FROM choice_masters WHERE id=?",(item_id,)).fetchone()
        if row and ((row[0]=="status" and row[1] in (*STANDARD_STATUSES,*STATUS_PROGRESS)) or (row[0]=="procurement_type" and row[1] in PROCUREMENT_TYPES)):
            raise ValueError("標準の業務ルールは削除できません。")
        self.conn.execute("DELETE FROM choice_masters WHERE id=?",(item_id,)); self.conn.commit()
    def master_summary(self)->dict[str,list[str]]:return {"発注先":self.vendor_display_values(),"加工内容":self.master_values("processing_details"),"手配区分":self.master_values("procurement_type"),"ステータス":self.master_values("status")}


    def upsert_procurement_rows(self, rows: list[dict[str, Any]], source_file: str) -> tuple[int, int, list[str]]:
        """製番×組立工程×品番×工程順で手配工程を追加・更新する。"""
        now = datetime.now().isoformat(timespec="seconds")
        added = updated = 0
        errors: list[str] = []
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            for i, row in enumerate(rows, start=1):
                if str(row.get("supply_kind") or "").strip() not in ("", "通常", "通常手配"):
                    errors.append(f"{i}行目: 追加・まとめ手配は通常手配の取り込み対象外です")
                    continue
                prod = str(row.get("production_no") or "").strip()
                assembly = str(row.get("assembly_process") or "").strip()
                part_no = str(row.get("part_no") or "").strip()
                try:
                    process_order = int(float(row.get("process_order")))
                except (TypeError, ValueError):
                    errors.append(f"{i}行目: 工程順を整数として解釈できません")
                    continue
                if not prod or not assembly or not part_no:
                    errors.append(f"{i}行目: 製番・組立工程・品番のいずれかが空です")
                    continue
                part = self.conn.execute(
                    """SELECT pt.id FROM parts pt JOIN production_orders po ON po.id=pt.production_order_id
                       WHERE po.production_no=? AND po.assembly_process=? AND pt.part_no=?""",
                    (prod, assembly, part_no),
                ).fetchone()
                if not part:
                    errors.append(f"{i}行目: {prod} × {assembly} × {part_no} が部品表にありません")
                    continue
                # Existing rows retain fields not mapped in this import (including actuals).
                exists = self.conn.execute(
                    "SELECT * FROM procurements WHERE part_id=? AND process_order=? AND is_additional=0",
                    (part["id"], process_order),
                ).fetchone()
                original_fields = set(row)
                if exists:
                    row = dict(row)
                    for field in ("procurement_type", "processing_details", "vendor", "due_date", "issue_date", "actual_received_date", "status", "notes"):
                        if field not in row:
                            row[field] = exists[field]
                invalid = [field for field in ("requested_due_date", "response_due_date")
                           if field in row and row[field] is not None and str(row[field]).strip() and parse_date(row[field]) is None]
                if invalid:
                    errors.append(f"{i}行目: 指示納期または回答納期の日付が不正です")
                    continue
                status = str(row.get("status") or "未手配").strip()
                if "status" in original_fields and status == "完了":
                    errors.append(f"{i}行目: 工程完了は製作指示の実績から登録してください")
                    continue
                if status in ("入庫済（確認）", "入庫確認済", "入庫"): status = "入庫済"
                from progress_logistics import STAGES
                valid_statuses=list(self.master_values("status") or STATUSES)+list(STAGES)
                if status not in valid_statuses and (not exists or "status" in original_fields):
                    errors.append(f"{i}行目: 状態 '{status}' は未定義のため「未手配」を使用しました")
                    status = "未手配"
                values = (
                    str(row.get("procurement_type") or "加工").strip(),
                    str(row.get("processing_details") or "").strip(),
                    str(row.get("vendor") or "").strip(),
                    parse_date(row.get("due_date")), parse_date(row.get("issue_date")),
                    parse_date(row.get("actual_received_date")), status,
                    str(row.get("notes") or "").strip(), now,
                )
                proposed = dict(zip(("procurement_type", "processing_details", "vendor", "due_date", "issue_date", "actual_received_date", "status", "notes"), values[:-1]))
                proposed.update(part_id=part["id"], process_order=process_order)
                for field in ("requested_due_date", "response_due_date"):
                    if field in row:
                        proposed[field] = parse_date(row[field])
                try:
                    check_individual_progress(self.conn, proposed, exists)
                    from progress_logistics import validate_linked_edit
                    validate_linked_edit(self.conn, exists["id"] if exists else None, exists["status"] if exists else None, status)
                except ProcurementConflict as exc:
                    errors.append(f"{i}行目: {exc}")
                    continue
                if exists:
                    self.conn.execute(
                        """UPDATE procurements SET procurement_type=?, processing_details=?, vendor=?,
                           due_date=?, issue_date=?, actual_received_date=?, status=?, notes=?, updated_at=?
                           WHERE id=?""", values + (exists["id"],)
                    )
                    if "planned_start_date" in row:
                        self.conn.execute("UPDATE procurements SET planned_start_date=? WHERE id=?", (parse_date(row.get("planned_start_date")), exists["id"]))
                    for field in ("requested_due_date", "response_due_date"):
                        if field in row:
                            self.conn.execute(f"UPDATE procurements SET {field}=? WHERE id=?", (parse_date(row[field]), exists["id"]))
                    updated += 1
                else:
                    self.conn.execute(
                        """INSERT INTO procurements(part_id, process_order, procurement_type, processing_details,
                           vendor, due_date, issue_date, actual_received_date, status, notes, created_at, updated_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (part["id"], process_order) + values[:-1] + (now, now),
                    )
                    if "planned_start_date" in row:
                        self.conn.execute("UPDATE procurements SET planned_start_date=? WHERE part_id=? AND process_order=? AND is_additional=0", (parse_date(row.get("planned_start_date")), part["id"], process_order))
                    for field in ("requested_due_date", "response_due_date"):
                        if field in row:
                            self.conn.execute(f"UPDATE procurements SET {field}=? WHERE part_id=? AND process_order=? AND is_additional=0", (parse_date(row[field]), part["id"], process_order))
                    added += 1
            self.conn.execute(
                "INSERT INTO import_history(imported_at, source_file, row_count, notes) VALUES (?, ?, ?, ?)",
                (now, source_file, added + updated, "手配工程取り込み\n" + "\n".join(errors[:20])),
            )
            self.conn.commit()
            return added, updated, errors

    def list_route_masters(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            """SELECT rm.*, im.part_name AS item_name, im.material AS item_material, COUNT(rs.id) AS step_count
               FROM route_masters rm LEFT JOIN item_masters im ON im.part_no=rm.part_no LEFT JOIN route_master_steps rs ON rs.route_master_id=rm.id
               GROUP BY rm.id ORDER BY rm.part_no, rm.route_name"""
        ).fetchall()

    def get_route_master(self, master_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM route_masters WHERE id=?", (master_id,)).fetchone()

    def save_route_master(self, part_no: str, route_name: str, notes: str = "", master_id: int | None = None) -> int:
        from item_master import get_item
        part_no = part_no.strip()
        old = self.get_route_master(master_id) if master_id is not None else None
        if (old is None or old["part_no"] != part_no) and not get_item(self.conn, part_no):
            raise ValueError("先に品目マスタに品番を登録してください。")
        now = datetime.now().isoformat(timespec="seconds")
        if master_id is None:
            cur = self.conn.execute(
                "INSERT INTO route_masters(part_no,route_name,notes,created_at,updated_at) VALUES(?,?,?,?,?)",
                (part_no.strip(), route_name.strip() or "標準工程", notes.strip(), now, now),
            )
            master_id = cur.lastrowid
        else:
            self.conn.execute(
                "UPDATE route_masters SET part_no=?,route_name=?,notes=?,updated_at=? WHERE id=?",
                (part_no.strip(), route_name.strip() or "標準工程", notes.strip(), now, master_id),
            )
        self.conn.commit()
        return int(master_id)

    def delete_route_master(self, master_id: int) -> None:
        self.conn.execute("DELETE FROM route_masters WHERE id=?", (master_id,)); self.conn.commit()

    def list_route_steps(self, master_id: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM route_master_steps WHERE route_master_id=? ORDER BY process_order,id", (master_id,)
        ).fetchall()

    def save_route_step(self, data: dict[str, Any], step_id: int | None = None) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        fields = ["route_master_id","process_order","procurement_type","processing_details","vendor","lead_time_days","notes"]
        vals = [data.get(f) for f in fields]
        if step_id is None:
            self.conn.execute(
                f"INSERT INTO route_master_steps({','.join(fields)},created_at,updated_at) VALUES({','.join(['?']*len(fields))},?,?)",
                vals + [now, now],
            )
        else:
            self.conn.execute(
                f"UPDATE route_master_steps SET {','.join(f'{f}=?' for f in fields)},updated_at=? WHERE id=?",
                vals + [now, step_id],
            )
        self.conn.commit()

    def delete_route_step(self, step_id: int) -> None:
        self.conn.execute("DELETE FROM route_master_steps WHERE id=?", (step_id,)); self.conn.commit()

    def upsert_route_master_rows(self, rows: list[dict[str, Any]], source_file: str, *, skip_existing=True, skipped=None, approved_processing=None) -> tuple[int, list[str]]:
        from item_master import get_item
        from processing_master import unregistered_processing_name, register_processing_name
        now = datetime.now().isoformat(timespec="seconds")
        count = 0; errors: list[str] = []
        with self.conn:
            for i,row in enumerate(rows,start=1):
                part_no=str(row.get("part_no") or "").strip(); route_name=str(row.get("route_name") or "標準工程").strip()
                empty_step = row.get("process_order") in (None, "") and not any(row.get(k) not in (None, "") for k in ("procurement_type","processing_details","vendor","lead_time_days","notes"))
                try: process_order=None if empty_step else int(float(row.get("process_order")))
                except (TypeError,ValueError,OverflowError): errors.append(f"{i}行目: 工程順を整数として解釈できません"); continue
                if not part_no: errors.append(f"{i}行目: 品番が空です"); continue
                rm=self.conn.execute("SELECT id FROM route_masters WHERE part_no=? AND route_name=?",(part_no,route_name)).fetchone()
                # Determine duplicates and processing-name approval before updating master or steps.
                old=self.conn.execute("SELECT procurement_type,processing_details FROM route_master_steps WHERE route_master_id=? AND process_order=?",(rm["id"],process_order)).fetchone() if rm and not empty_step else None
                if skip_existing and rm and (empty_step or old is not None):
                    if skipped is not None: skipped.append(f"{i}行目: {part_no} / {route_name} / {process_order if process_order is not None else 'マスタ'}")
                    continue
                if not rm and not get_item(self.conn,part_no):
                    errors.append(f"{i}行目: 品番 {part_no} は品目マスタに未登録です")
                    continue
                if approved_processing is not None and not empty_step:
                    missing=unregistered_processing_name(self.conn,str(row.get("procurement_type") or "加工").strip(),str(row.get("processing_details") or "").strip(),previous=old)
                    if missing and missing not in approved_processing:
                        errors.append(f"{i}行目: 加工内容「{missing}」はマスタ未登録のためスキップしました")
                        continue
                    if missing:
                        register_processing_name(self.conn,missing)
                if not rm:
                    cur=self.conn.execute("INSERT INTO route_masters(part_no,route_name,notes,created_at,updated_at) VALUES(?,?,?,?,?)",(part_no,route_name,str(row.get("master_notes") or "").strip(),now,now)); master_id=cur.lastrowid
                else:
                    master_id=rm["id"]
                    if not skip_existing and "master_notes" in row:
                        self.conn.execute("UPDATE route_masters SET notes=?,updated_at=? WHERE id=?",(str(row.get("master_notes") or "").strip(),now,master_id))
                if empty_step:
                    continue
                try: lead=max(0,int(float(row.get("lead_time_days") or 0)))
                except (TypeError,ValueError,OverflowError): lead=0; errors.append(f"{i}行目: 標準LTを0日として取り込みました")
                self.conn.execute(
                    """INSERT INTO route_master_steps(route_master_id,process_order,procurement_type,processing_details,vendor,lead_time_days,notes,created_at,updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(route_master_id,process_order) DO UPDATE SET procurement_type=excluded.procurement_type,
                       processing_details=excluded.processing_details,vendor=excluded.vendor,lead_time_days=excluded.lead_time_days,
                       notes=excluded.notes,updated_at=excluded.updated_at""",
                    (master_id,process_order,str(row.get("procurement_type") or "加工").strip(),str(row.get("processing_details") or "").strip(),str(row.get("vendor") or "").strip(),lead,str(row.get("notes") or "").strip(),now,now),
                ); count+=1
            self.conn.execute("INSERT INTO import_history(imported_at,source_file,row_count,notes) VALUES(?,?,?,?)",(now,source_file,count,"工程マスタ取り込み\n"+"\n".join(errors[:20])))
        return count,errors

    def matching_route_masters(self, part_no: str) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM route_masters WHERE part_no=? ORDER BY route_name", (part_no,)).fetchall()

    def apply_route_master(self, part_id: int, master_id: int, replace_existing: bool = False) -> tuple[int,int]:
        now=datetime.now().isoformat(timespec="seconds")
        if replace_existing and (bulk := active_bulk_number(self.conn, part_id)):
            raise ProcurementConflict(f"まとめ手配 {bulk} の構成元は強制再展開できません。構成編集・計画取消を確認してください。")
        if replace_existing:
            check_part_progress_for_removal(self.conn, part_id, normal_only=True)
            self.conn.execute("DELETE FROM procurements WHERE part_id=? AND is_additional=0",(part_id,))
        added=skipped=0
        for step in self.list_route_steps(master_id):
            exists=self.conn.execute("SELECT 1 FROM procurements WHERE part_id=? AND process_order=? AND is_additional=0",(part_id,step["process_order"])).fetchone()
            if exists: skipped+=1; continue
            self.conn.execute("""INSERT INTO procurements(part_id,process_order,procurement_type,processing_details,vendor,status,notes,created_at,updated_at)
                VALUES(?,?,?,?,?,'未手配',?,?,?)""",(part_id,step["process_order"],step["procurement_type"],step["processing_details"],step["vendor"],step["notes"],now,now)); added+=1
        self.conn.commit(); return added,skipped

    def progress_tree_rows(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            """
            SELECT po.id AS order_id, po.series, po.production_no, po.delivery_user, po.assembly_process,
                   po.due_date AS order_due_date, po.parts_completion_date,
                   po.parts_issue_start_date, po.state AS order_state,
                   pt.id AS part_id, pt.part_no, pt.part_name, pt.quantity,
                   pr.id AS procurement_id, pr.process_order, pr.procurement_type,
                   pr.processing_details, pr.vendor, pr.notes AS procurement_notes, pr.due_date AS procurement_due_date,
                   pr.issue_date, pr.actual_received_date, pr.status AS procurement_status,
                   pr.is_additional, pr.route_id, pr.additional_quantity, pr.reason, pr.proposer, pr.approver, pr.remarks
            FROM production_orders po
            LEFT JOIN parts pt ON pt.production_order_id = po.id
            LEFT JOIN procurements pr ON pr.part_id = pt.id
            ORDER BY po.due_date, po.production_no, po.assembly_process, pt.part_no, pr.is_additional, pr.route_id, pr.process_order, pr.id
            """
        ).fetchall()


def create_calendar_date_edit(initial: str | None = None) -> QDateEdit:
    """Calendar input: keep a valid existing date, otherwise start at today."""
    edit = QDateEdit()
    edit.setCalendarPopup(True)
    edit.setDisplayFormat("yyyy/MM/dd")
    edit.setMinimumDate(QDate(2000, 1, 1))
    edit.setMaximumDate(QDate(9999, 12, 31))
    parsed = QDate.fromString(initial or "", "yyyy-MM-dd")
    edit.setDate(parsed if parsed.isValid() else QDate.currentDate())
    return edit


class DateField(QWidget):
    """Optional date; unset is explicit rather than a sentinel calendar date."""
    def __init__(self):
        super().__init__()
        self.editor = create_calendar_date_edit()
        self.unset = QCheckBox("未設定")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.editor, 1)
        layout.addWidget(self.unset)
        self.editor.dateChanged.connect(self._date_selected)
        self.editor.calendarWidget().clicked.connect(self._date_selected)
        self.editor.calendarWidget().activated.connect(self._date_selected)
        self.unset.toggled.connect(self._unset_changed)

    def _date_selected(self, _date):
        self.unset.setChecked(False)

    def _unset_changed(self, checked):
        if checked:
            old = self.editor.blockSignals(True)
            try:
                self.editor.setDate(QDate.currentDate())
            finally:
                self.editor.blockSignals(old)

    def set_iso(self, value: str | None) -> None:
        parsed = QDate.fromString(value or "", "yyyy-MM-dd")
        if parsed.isValid():
            self.editor.setDate(parsed)
            self.unset.setChecked(False)
        else:
            self.unset.setChecked(True)
            self._unset_changed(True)

    def iso(self) -> str | None:
        if self.unset.isChecked():
            return None
        return self.editor.date().toString("yyyy-MM-dd")


def choose_assembly_finish_date(parent, production_no, existing_due):
    dialog = QDialog(parent)
    dialog.setWindowTitle("最終組立完了予定日")
    form = QFormLayout(dialog)
    form.addRow(QLabel(f"製番 {production_no} の最終組立完了予定日を指定してください。"))
    editor = create_calendar_date_edit(existing_due)
    form.addRow("最終組立完了予定日", editor)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addRow(buttons)
    if not dialog.exec():
        return None
    return editor.date().toString("yyyy-MM-dd")


class OrderDialog(QDialog):
    def __init__(self, parent=None, row: sqlite3.Row | None = None):
        super().__init__(parent)
        self.setWindowTitle("生産計画")
        self.resize(520, 620)
        layout = QFormLayout(self)

        self.conn = parent.db.conn
        self.series = QComboBox()
        self.series.setEditable(True)
        self.series.addItems([r[0] for r in self.conn.execute("SELECT DISTINCT series FROM assembly_process_masters ORDER BY series")])
        self.series.setCurrentIndex(-1)
        self.production_no = QLineEdit()
        self.delivery_user = QLineEdit()
        self.due_date = DateField()
        self.assembly_process = QComboBox()
        self.assembly_process.setEditable(True)
        self.series.currentTextChanged.connect(self.refresh_processes)
        self.refresh_processes()
        self.parts_completion_date = DateField()
        self.parts_issue_start_date = DateField()
        self.parts_issue_end_date = DateField()
        self.assembly_start_date = DateField()
        self.assembly_finish_date = DateField()
        self.assembly_finish_date.set_iso(None)
        self.witness_date = DateField()
        self.shipping_date = DateField()
        self.priority = QSpinBox()
        self.priority.setRange(1, 5)
        self.priority.setValue(3)
        self.state = QComboBox()
        self.state.addItems(ORDER_STATES)
        self.state.setEnabled(False)
        self.state.setToolTip("組立実績タブで状態を変更してください。")
        self.notes = QTextEdit()
        for field in (self.parts_completion_date, self.parts_issue_start_date, self.parts_issue_end_date, self.assembly_start_date, self.assembly_finish_date, self.witness_date, self.shipping_date):
            field.set_iso(None)

        widgets = [
            ("機種", self.series),
            ("製番", self.production_no),
            ("納入先ユーザー", self.delivery_user),
            ("顧客納期", self.due_date),
            ("組立工程ID", self.assembly_process),
            ("部品集結日", self.parts_completion_date),
            ("部品出庫開始日", self.parts_issue_start_date),
            ("部品出庫完了日", self.parts_issue_end_date),
            ("組立開始日", self.assembly_start_date),
            ("組立完了予定日", self.assembly_finish_date),
            ("立会日", self.witness_date),
            ("出荷予定日", self.shipping_date),
            ("優先度（1=最優先）", self.priority),
            ("状態", self.state),
            ("備考", self.notes),
        ]
        for label, widget in widgets:
            layout.addRow(label, widget)

        calc = QPushButton("顧客納期から逆算…")
        calc.clicked.connect(self.calculate_dates)
        layout.addRow(calc)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.validate_and_accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

        if row:
            self.series.setCurrentText(row["series"])
            self.production_no.setText(row["production_no"])
            self.delivery_user.setText(row["delivery_user"] or "")
            self.due_date.set_iso(row["due_date"])
            self.set_process(row["assembly_process"] or "")
            has_parts = self.conn.execute("SELECT 1 FROM parts WHERE production_order_id=?", (row["id"],)).fetchone()
            has_siblings = self.conn.execute("SELECT 1 FROM production_orders WHERE production_no=? AND id<>?", (row["production_no"],row["id"])).fetchone()
            if has_parts or has_siblings:
                self.series.setEnabled(False)
                self.series.setToolTip("複数工程または部品表がある機種変更は未対応です。")
            if has_parts or self.conn.execute("SELECT 1 FROM assembly_plan_master_links WHERE production_order_id=?", (row["id"],)).fetchone():
                self.assembly_process.setEnabled(False)
                if not has_parts and not has_siblings:
                    old_series = row['series']
                    def change_series(text):
                        changed = text.strip() != old_series
                        self.assembly_process.setEnabled(changed)
                        if not changed:
                            self.set_process(row['assembly_process'])
                    self.series.currentTextChanged.connect(change_series)
            self.parts_completion_date.set_iso(row["parts_completion_date"])
            self.parts_issue_start_date.set_iso(row["parts_issue_start_date"])
            self.parts_issue_end_date.set_iso(row["parts_issue_end_date"])
            self.assembly_start_date.set_iso(row["assembly_start_date"])
            self.assembly_finish_date.set_iso(row["assembly_finish_date"])
            self.witness_date.set_iso(row["witness_date"])
            self.shipping_date.set_iso(row["shipping_date"])
            self.priority.setValue(row["priority"])
            self.state.setCurrentText(row["state"])
            self.notes.setPlainText(row["notes"] or "")

    def refresh_processes(self, *_):
        self.assembly_process.clear()
        self.assembly_process.addItem("（未展開）", "")
        for m in self.conn.execute('SELECT id, process_order, process_name FROM assembly_process_masters WHERE series=? ORDER BY process_order,id', (self.series.currentText().strip(),)):
            code = format_assembly_master_id(m['id'])
            self.assembly_process.addItem(f"{code} / {m['process_name']}", code)
        self.assembly_process.setCurrentIndex(0)

    def process_value(self):
        i = self.assembly_process.currentIndex()
        if i >= 0 and self.assembly_process.currentText() == self.assembly_process.itemText(i):
            return self.assembly_process.itemData(i)
        return self.assembly_process.currentText().strip()

    def set_process(self, code):
        i = self.assembly_process.findData(code)
        if i >= 0:
            self.assembly_process.setCurrentIndex(i)
        else:
            self.assembly_process.setEditText(code)

    def calculate_dates(self):
        if not self.process_value():
            QMessageBox.information(self, "逆算", "組立工程マスタから展開後、組立日程の試算を実行してください。")
            return
        if not self.due_date.iso():
            QMessageBox.warning(self, "逆算", "顧客納期を指定してください。")
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("逆算条件（稼働日）")
        form = QFormLayout(dlg)
        form.addRow(QLabel("最終工程の立会・出荷までの期間を指定してください。0日は同日です。"))
        inputs = []
        for label in ("出荷→顧客納期", "立会→出荷", "組立完了→立会"):
            spin = QSpinBox(); spin.setRange(0, 3650)
            form.addRow(label, spin); inputs.append(spin)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept); buttons.rejected.connect(dlg.reject); form.addRow(buttons)
        if not dlg.exec(): return
        try:
            values = preview_registration(self.conn, self.series.currentText().strip(), self.process_value(), self.due_date.iso(), tuple(w.value() for w in inputs))
        except (ValueError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "逆算できません", str(exc)); return
        if QMessageBox.question(self, "試算反映", "試算日程を入力欄に反映しますか？保存するまではDBを更新しません。", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        for key, value in values.items():
            getattr(self, key).set_iso(value)

    def validate_and_accept(self):
        if not self.series.currentText().strip() or not self.production_no.text().strip():
            QMessageBox.warning(self, "入力不足", "製品シリーズと製番は必須です。")
            return
        self.accept()

    def data(self) -> dict[str, Any]:
        return {
            "series": self.series.currentText().strip(),
            "production_no": self.production_no.text().strip(),
            "delivery_user": self.delivery_user.text().strip(),
            "due_date": self.due_date.iso(),
            "assembly_process": self.process_value(),
            "parts_completion_date": self.parts_completion_date.iso(),
            "parts_issue_start_date": self.parts_issue_start_date.iso(),
            "parts_issue_end_date": self.parts_issue_end_date.iso(),
            "assembly_start_date": self.assembly_start_date.iso(),
            "assembly_finish_date": self.assembly_finish_date.iso(),
            "witness_date": self.witness_date.iso(),
            "shipping_date": self.shipping_date.iso(),
            "priority": self.priority.value(),
            "state": self.state.currentText(),
            "notes": self.notes.toPlainText().strip(),
        }


@dataclass
class ImportData:
    frame: pd.DataFrame
    header_row: int
    source_file: str


def read_tabular_file(path: str, header_aliases: dict[str, list[str]], sheet_names=()) -> ImportData:
    suffix = Path(path).suffix.lower()
    sheet = 0
    csv_options = {"encoding_errors": "replace"}
    master_options = {}
    if sheet_names:
        master_options = {"keep_default_na": False}
        if suffix == ".csv":
            raw_bytes = Path(path).read_bytes()
            for encoding in ("utf-8-sig", "cp932"):
                try:
                    raw_bytes.decode(encoding)
                    csv_options = {"encoding": encoding}
                    break
                except UnicodeDecodeError:
                    continue
            else:
                raise ValueError("CSVの文字コードを確認してください（UTF-8 / CP932）。")
    if suffix in (".xls", ".xlsx") and sheet_names:
        with pd.ExcelFile(path, engine="xlrd" if suffix == ".xls" else "openpyxl") as book:
            sheet = next((name for name in sheet_names if name in book.sheet_names), 0)
    if suffix == ".csv":
        raw = pd.read_csv(path, header=None, dtype=object, **csv_options, **master_options)
    elif suffix == ".xls":
        raw = pd.read_excel(path, sheet_name=sheet, header=None, dtype=object, engine="xlrd", **master_options)
    else:
        raw = pd.read_excel(path, sheet_name=sheet, header=None, dtype=object, engine="openpyxl", **master_options)

    if len(raw) and any(normalize_header(c) == normalize_header("参照専用（取込不可）") for c in raw.iloc[0]):
        raise ValueError("実績参照専用のシートは取り込めません。元の登録用シートを使用してください。")
    best_row = 0
    best_score = -1
    alias_values = {normalize_header(a) for values in header_aliases.values() for a in values}
    for idx in range(min(20, len(raw))):
        values = [normalize_header(v) for v in raw.iloc[idx].tolist()]
        score = sum(1 for v in values if v in alias_values)
        if score > best_score:
            best_score = score
            best_row = idx

    if suffix == ".csv":
        frame = pd.read_csv(path, header=best_row, dtype=object, **csv_options, **master_options)
    elif suffix == ".xls":
        frame = pd.read_excel(path, sheet_name=sheet, header=best_row, dtype=object, engine="xlrd", **master_options)
    else:
        frame = pd.read_excel(path, sheet_name=sheet, header=best_row, dtype=object, engine="openpyxl", **master_options)
    if any(normalize_header(c) == normalize_header("参照専用（取込不可）") for c in frame.columns):
        raise ValueError("実績参照専用のシートは取り込めません。元の登録用シートを使用してください。")
    frame = frame.dropna(how="all").reset_index(drop=True)
    return ImportData(frame=frame, header_row=best_row, source_file=path)


def read_master_clipboard(text: str) -> ImportData:
    rows = csv.reader(io.StringIO(text), delimiter="\t", strict=True)
    header = next(rows, None)
    if not header or not all(h.strip() for h in header) or len(set(header)) != len(header):
        raise ValueError("見出し行を確認してください。")
    if any(normalize_header(c) == normalize_header("参照専用（取込不可）") for c in header):
        raise ValueError("実績参照専用のシートは取り込めません。")
    data = []
    for row in rows:
        if not any(v.strip() for v in row):
            continue
        if len(row) != len(header):
            raise ValueError("見出しとデータの列数が異なります。")
        data.append(row)
    if not data:
        raise ValueError("登録対象がありません。")
    return ImportData(pd.DataFrame(data, columns=header), 0, "clipboard")


def read_entry_source(parent, title, labels, aliases, sheet_names, *, paste=False):
    if paste:
        text = show_tabular_entry(parent, title + "：Excel貼り付け", list(labels.values()),
                                  help_text="登録項目を入力し、次の画面で列対応と登録内容を確認します。")
        return read_master_clipboard(text) if text is not None else None
    path, _ = QFileDialog.getOpenFileName(parent, title, str(APP_DIR),
                                        "表形式ファイル (*.csv *.xls *.xlsx)")
    return read_tabular_file(path, aliases, sheet_names) if path else None


class ImportDialog(QDialog):
    def __init__(
        self, import_data: ImportData, target_labels: dict[str, str],
        header_aliases: dict[str, list[str]], required_targets: set[str],
        title: str, parent=None, *, master_update_option=False
    ):
        super().__init__(parent)
        self.import_data = import_data
        self.target_labels = {**target_labels, "ignore": "取り込まない"}
        self.header_aliases = header_aliases
        self.required_targets = required_targets
        self.setWindowTitle(title)
        self.resize(980, 650)
        root = QVBoxLayout(self)

        root.addWidget(QLabel(
            f"検出ヘッダー行: {import_data.header_row + 1}行目 / "
            f"データ件数: {len(import_data.frame)}件"
        ))

        self.mapping_table = QTableWidget(len(import_data.frame.columns), 3)
        self.mapping_table.setHorizontalHeaderLabels(["元データ列", "取り込み先", "自動判定"])
        self.mapping_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.combos: list[QComboBox] = []

        used_targets = set()
        for row, col in enumerate(import_data.frame.columns):
            col_text = str(col)
            normalized = normalize_header(col_text)
            guessed = "ignore"
            for target, aliases in self.header_aliases.items():
                if normalized in {normalize_header(a) for a in aliases}:
                    guessed = target
                    break
            if guessed in used_targets and guessed not in ("ignore",):
                guessed = "ignore"
            used_targets.add(guessed)

            self.mapping_table.setItem(row, 0, QTableWidgetItem(col_text))
            combo = QComboBox()
            for key, label in self.target_labels.items():
                combo.addItem(label, key)
            combo.setCurrentIndex(combo.findData(guessed))
            self.mapping_table.setCellWidget(row, 1, combo)
            self.mapping_table.setItem(
                row, 2, QTableWidgetItem("自動" if guessed != "ignore" else "未設定")
            )
            self.combos.append(combo)

        root.addWidget(self.mapping_table)

        preview = QTableWidget(min(10, len(import_data.frame)), len(import_data.frame.columns))
        preview.setHorizontalHeaderLabels([str(c) for c in import_data.frame.columns])
        preview.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        for r in range(preview.rowCount()):
            for c in range(preview.columnCount()):
                value = import_data.frame.iloc[r, c]
                preview.setItem(r, c, QTableWidgetItem("" if pd.isna(value) else str(value)))
        group = QGroupBox("先頭10件プレビュー")
        gl = QVBoxLayout(group)
        gl.addWidget(preview)
        root.addWidget(group)

        if master_update_option:
            self.update_existing = QCheckBox("既存も更新（未選択の場合は重複をスキップ）")
            root.addWidget(self.update_existing)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.validate_mapping)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def validate_mapping(self):
        targets = [combo.currentData() for combo in self.combos]
        missing = self.required_targets - set(targets)
        if missing:
            missing_labels = "、".join(self.target_labels.get(x, x) for x in sorted(missing))
            QMessageBox.warning(self, "列対応不足", f"必須列（{missing_labels}）を割り当ててください。")
            return
        duplicates = {x for x in targets if x != "ignore" and targets.count(x) > 1}
        if duplicates:
            QMessageBox.warning(self, "列対応重複", "同じ取り込み先が複数列に割り当てられています。")
            return
        self.accept()

    def mapped_rows(self) -> list[dict[str, Any]]:
        mappings = {}
        for index, combo in enumerate(self.combos):
            target = combo.currentData()
            if target != "ignore":
                mappings[target] = self.import_data.frame.columns[index]
        rows = []
        for _, source_row in self.import_data.frame.iterrows():
            item = {}
            for target, source_col in mappings.items():
                value = source_row[source_col]
                item[target] = None if pd.isna(value) else value
            rows.append(item)
        return rows


class TargetMappingDialog(QDialog):
    """取り込み先項目を固定表示し、各項目へ元データ列を割り当てる列対応画面。

    BOMのように必須項目を見落としやすい取り込みで、
    「組立工程」を含む全取り込み先を常に画面上へ表示する。
    """
    def __init__(
        self, import_data: ImportData, target_labels: dict[str, str],
        header_aliases: dict[str, list[str]], required_targets: set[str],
        title: str, parent=None
    ):
        super().__init__(parent)
        self.import_data = import_data
        self.target_labels = target_labels
        self.header_aliases = header_aliases
        self.required_targets = required_targets
        self.setWindowTitle(title)
        self.resize(980, 720)
        root = QVBoxLayout(self)

        required_text = "、".join(target_labels[k] for k in target_labels if k in required_targets)
        root.addWidget(QLabel(
            f"検出ヘッダー行: {import_data.header_row + 1}行目 / "
            f"データ件数: {len(import_data.frame)}件\n"
            f"必須項目: {required_text}"
        ))

        self.mapping_table = QTableWidget(len(target_labels), 3)
        self.mapping_table.setHorizontalHeaderLabels(["取り込み先項目", "元データ列", "必須"])
        self.mapping_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.combos: dict[str, QComboBox] = {}

        normalized_columns = {normalize_header(str(c)): c for c in import_data.frame.columns}
        used_columns = set()
        for row, (target, label) in enumerate(target_labels.items()):
            label_item = QTableWidgetItem(label)
            if target in required_targets:
                font = label_item.font(); font.setBold(True); label_item.setFont(font)
            self.mapping_table.setItem(row, 0, label_item)

            combo = QComboBox()
            combo.addItem("（取り込まない）", None)
            for col in import_data.frame.columns:
                combo.addItem(str(col), col)

            guessed_column = None
            for alias in header_aliases.get(target, []):
                candidate = normalized_columns.get(normalize_header(alias))
                if candidate is not None and candidate not in used_columns:
                    guessed_column = candidate
                    break
            if guessed_column is not None:
                combo.setCurrentIndex(combo.findData(guessed_column))
                used_columns.add(guessed_column)

            self.mapping_table.setCellWidget(row, 1, combo)
            self.mapping_table.setItem(row, 2, QTableWidgetItem("必須" if target in required_targets else "任意"))
            self.combos[target] = combo

        root.addWidget(self.mapping_table)

        preview = QTableWidget(min(10, len(import_data.frame)), len(import_data.frame.columns))
        preview.setHorizontalHeaderLabels([str(c) for c in import_data.frame.columns])
        preview.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        for r in range(preview.rowCount()):
            for c in range(preview.columnCount()):
                value = import_data.frame.iloc[r, c]
                preview.setItem(r, c, QTableWidgetItem("" if pd.isna(value) else str(value)))
        group = QGroupBox("先頭10件プレビュー")
        gl = QVBoxLayout(group); gl.addWidget(preview); root.addWidget(group)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.validate_mapping)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def validate_mapping(self):
        selected = {target: combo.currentData() for target, combo in self.combos.items()}
        missing = [target for target in self.required_targets if selected.get(target) is None]
        if missing:
            labels = "、".join(self.target_labels.get(x, x) for x in missing)
            QMessageBox.warning(self, "列対応不足", f"必須列（{labels}）へ元データ列を割り当ててください。")
            return
        columns = [column for column in selected.values() if column is not None]
        if len(columns) != len(set(columns)):
            QMessageBox.warning(self, "列対応重複", "同じ元データ列が複数の取り込み先へ割り当てられています。")
            return
        self.accept()

    def mapped_rows(self) -> list[dict[str, Any]]:
        mappings = {target: combo.currentData() for target, combo in self.combos.items() if combo.currentData() is not None}
        rows = []
        for _, source_row in self.import_data.frame.iterrows():
            item = {}
            for target, source_col in mappings.items():
                value = source_row[source_col]
                item[target] = None if pd.isna(value) else value
            rows.append(item)
        return rows


class DashboardWidget(QWidget):
    """手配と組立実績に基づく進捗・遅延・要対応の俯瞰。"""

    procurement_requested = Signal(int)  # 要対応行から進捗ツリーへ移動するための手配工程ID
    assembly_requested = Signal(int)  # 組立実績への移動
    bottleneck_requested = Signal(str)  # 加工内容別の要対応工程一覧を開く

    STATUS_PROGRESS = STANDARD_PROGRESS

    def __init__(self, db: Database):
        super().__init__()
        self.db = db
        root = QVBoxLayout(self)

        filter_row = QHBoxLayout()
        self.series_filter = QComboBox()
        self.series_filter.addItem("すべて")
        self.state_filter = QComboBox()
        self.state_filter.addItems(["すべて", "正常", "要注意", "遅延"])
        self.search = QLineEdit()
        self.search.setPlaceholderText("製番・工程・品番・加工内容・発注先を検索")
        refresh_btn = _mes_action_button(QPushButton("更新"))
        filter_row.addWidget(QLabel("機種"))
        filter_row.addWidget(self.series_filter)
        filter_row.addWidget(QLabel("判定"))
        filter_row.addWidget(self.state_filter)
        filter_row.addWidget(self.search, 1)
        filter_row.addWidget(refresh_btn)
        root.addLayout(filter_row)

        cards = QHBoxLayout()
        self.card_labels = {}
        for key, title in [
            ("orders", "登録計画"),
            ("today_due", "本日納期"),
            ("today_issue", "本日出庫予定"),
            ("warning", "要注意計画"),
            ("late", "遅延計画"),
            ("unarranged", "未手配工程"),
            ("assembly_done", "組立完了（工程）"),
            ("assembly_attention", "組立要対応（工程）"),
        ]:
            box = QGroupBox(title)
            box_layout = QVBoxLayout(box)
            label = QLabel("0")
            label.setAlignment(Qt.AlignCenter)
            label.setStyleSheet("font-size: 24px; font-weight: bold;")
            box_layout.addWidget(label)
            cards.addWidget(box)
            self.card_labels[key] = label
        root.addLayout(cards)

        # 上段左右／上中下の境界を独立してドラッグ可能にする。
        # 分割位置はWindowsユーザーごとのQSettingsへ保存し、DBの仕様は変更しない。
        self.dashboard_layout_settings = QSettings("YAMA AYATO", "production_manager")
        self.dashboard_vertical_splitter = QSplitter(Qt.Vertical)
        self.dashboard_vertical_splitter.setHandleWidth(8)
        self.dashboard_vertical_splitter.setChildrenCollapsible(False)
        self.dashboard_horizontal_splitter = QSplitter(Qt.Horizontal)
        self.dashboard_horizontal_splitter.setHandleWidth(8)
        self.dashboard_horizontal_splitter.setChildrenCollapsible(False)
        self.series_table = QTableWidget()
        self.series_table.setColumnCount(8)
        self.series_table.setHorizontalHeaderLabels(
            ["機種", "計画数", "正常", "要注意", "遅延", "通常手配進捗", "組立完了数", "組立完了率"]
        )
        self.series_table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.series_table.horizontalHeader().setTextElideMode(Qt.TextElideMode.ElideRight)
        for col in range(self.series_table.columnCount()):
            self.series_table.setColumnWidth(col, max(64, self.series_table.horizontalHeader().sectionSizeHint(col) + 10))
        self.series_table.setAlternatingRowColors(True)
        self.series_table.setMinimumHeight(95)

        self.bottleneck_table = QTableWidget()
        self.bottleneck_table.setColumnCount(5)
        self.bottleneck_table.setHorizontalHeaderLabels(
            ["加工内容", "要対応", "未手配", "納期超過", "主な発注先"]
        )
        self.bottleneck_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.bottleneck_table.setAlternatingRowColors(True)
        self.bottleneck_table.setMinimumHeight(95)
        self.bottleneck_table.cellDoubleClicked.connect(self.open_bottleneck_details)

        self.dashboard_horizontal_splitter.addWidget(self.series_table)
        self.dashboard_horizontal_splitter.addWidget(self.bottleneck_table)
        self.dashboard_horizontal_splitter.setStretchFactor(0, 1)
        self.dashboard_horizontal_splitter.setStretchFactor(1, 1)
        self.dashboard_vertical_splitter.addWidget(self.dashboard_horizontal_splitter)

        self.order_table = QTableWidget()
        self.order_table.setColumnCount(15)
        self.order_table.setHorizontalHeaderLabels(
            ["機種", "製番", "納入先ユーザー", "組立工程", "顧客納期", "部品集結", "部品数", "手配工程", "通常手配進捗", "組立状態", "製番組立完了率", "判定",
             "組立完了予定", "主な手配停止原因", "組立要対応"]
        )
        self.order_table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.order_table.horizontalHeader().setTextElideMode(Qt.TextElideMode.ElideRight)
        for col in range(self.order_table.columnCount()):
            self.order_table.setColumnWidth(col, max(76, self.order_table.horizontalHeader().sectionSizeHint(col) + 12))
        self.order_table.setColumnWidth(14, 260)
        self.order_table.cellDoubleClicked.connect(self.open_order_assembly)
        self.order_table.setAlternatingRowColors(True)
        self.order_table.setSortingEnabled(True)
        self.order_table.setMinimumHeight(95)
        self.dashboard_vertical_splitter.addWidget(self.order_table)

        self.action_table = QTableWidget()
        self.action_table.setColumnCount(9)
        self.action_table.setHorizontalHeaderLabels(
            ["優先", "製番", "組立工程", "品番", "加工内容／組立", "発注先", "対応期限", "状態", "判定"]
        )
        self.action_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.action_table.setAlternatingRowColors(True)
        self.action_table.setSortingEnabled(True)
        self.action_table.setMinimumHeight(95)
        self.action_table.cellDoubleClicked.connect(self.open_action_procurement)
        action_panel = QWidget()
        action_layout = QVBoxLayout(action_panel)
        action_layout.setContentsMargins(0, 0, 0, 0)
        action_layout.addWidget(QLabel("今日の要対応（手配・組立） ※ダブルクリックで該当画面へ"))
        action_layout.addWidget(self.action_table, 1)
        self.dashboard_vertical_splitter.addWidget(action_panel)

        for section in range(3):
            self.dashboard_vertical_splitter.setStretchFactor(section, 1)
        # 最低限の可読領域を確保し、境界のドラッグで表が消えないようにする。
        self.dashboard_horizontal_splitter.setSizes([1, 1])
        self.dashboard_vertical_splitter.setSizes([2, 3, 3])
        horizontal_state = self.dashboard_layout_settings.value("dashboard/horizontal_splitter")
        vertical_state = self.dashboard_layout_settings.value("dashboard/vertical_splitter")
        if horizontal_state is not None:
            self.dashboard_horizontal_splitter.restoreState(horizontal_state)
        if vertical_state is not None:
            self.dashboard_vertical_splitter.restoreState(vertical_state)
        self.dashboard_horizontal_splitter.splitterMoved.connect(self.save_dashboard_splitters)
        self.dashboard_vertical_splitter.splitterMoved.connect(self.save_dashboard_splitters)
        root.addWidget(self.dashboard_vertical_splitter, 1)

        self.summary = QLabel()
        self.summary.setStyleSheet("font-weight: bold; padding: 4px;")
        root.addWidget(self.summary)

        self.series_filter.currentTextChanged.connect(self.refresh)
        self.state_filter.currentTextChanged.connect(self.refresh)
        self.search.textChanged.connect(self.refresh)
        refresh_btn.clicked.connect(self.refresh)

    def save_dashboard_splitters(self, _position: int, _index: int) -> None:
        """操作した分割位置を保存し、次回起動時にも復元する。"""
        self.dashboard_layout_settings.setValue(
            "dashboard/horizontal_splitter", self.dashboard_horizontal_splitter.saveState()
        )
        self.dashboard_layout_settings.setValue(
            "dashboard/vertical_splitter", self.dashboard_vertical_splitter.saveState()
        )

    def open_action_procurement(self, row_index: int, _column: int) -> None:
        """表示行の順序が変わっても、内部IDで移動先を確定する。"""
        item = self.action_table.item(row_index, 0)
        if item is None:
            return
        procurement_id = item.data(Qt.UserRole)
        if procurement_id is not None:
            if item.data(Qt.UserRole+1) == 'assembly':
                self.assembly_requested.emit(int(procurement_id))
            else:
                self.procurement_requested.emit(int(procurement_id))

    def open_order_assembly(self, row_index: int, _column: int) -> None:
        item = self.order_table.item(row_index, 0)
        if item is not None and item.data(Qt.UserRole) is not None:
            self.assembly_requested.emit(int(item.data(Qt.UserRole)))

    def open_bottleneck_details(self, row_index: int, _column: int) -> None:
        """ソート後も表示行に保持した加工内容で絞り込みを要求する。"""
        item = self.bottleneck_table.item(row_index, 0)
        if item is not None and item.data(Qt.UserRole) is not None:
            self.bottleneck_requested.emit(str(item.data(Qt.UserRole)))

    @classmethod
    def procurement_progress(cls, status):
        return cls.STATUS_PROGRESS.get(status or "未手配", 0)

    @staticmethod
    def make_progress_bar(value):
        bar = QProgressBar()
        bar.setRange(0, 100)
        bar.setValue(0 if value is None else value)
        bar.setFormat("未確定" if value is None else f"{value}%")
        bar.setMaximumHeight(20)
        return bar

    @staticmethod
    def procurement_judgement(row):
        if not row["procurement_id"]:
            return "手配なし", "darkorange", True
        if row["procurement_status"] == "出庫済":
            return "完了", "green", False
        today = date.today().isoformat()
        due = row["procurement_due_date"]
        target = row["parts_completion_date"] or row["parts_issue_start_date"]
        if not due:
            return "納期未設定", "darkorange", True
        if due < today:
            return "納期超過", "red", True
        if target and due > target:
            return "目標超過", "red", True
        if row["procurement_status"] == "未手配":
            return "未手配", "darkorange", True
        return "進行中", "blue", False

    @staticmethod
    def order_assessment(order_info):
        if order_info["late"] > 0:
            return "遅延", "red"
        if order_info["problems"] > 0:
            return "要注意", "darkorange"
        return "正常", "green"

    def refresh(self):
        order_rows = self.db.list_orders()
        tree_rows = self.db.progress_tree_rows()
        actual_attention = attention_index(self.db.conn, (r["procurement_id"] for r in tree_rows), date.today())
        completed_ids = completed_procurement_ids(self.db.conn)
        from bulk_issue import issue_index
        _, covered = bulk_progress_view(self.db.conn)
        issued = issue_index(self.db.conn)
        part_summaries = normal_part_progress_index(
            tree_rows, self.db.list_procurements(), completed_ids, self.STATUS_PROGRESS,
            started_procurement_ids(self.db.conn), covered, issued)
        from assembly_dashboard import assembly_dashboard_snapshot
        assembly_facts, assembly_series, assembly_product, assembly_total, assembly_counts = assembly_dashboard_snapshot(
            order_rows, pending_parts(tree_rows, covered, issued),
            pending_sub_assys(self.db.conn, order_rows), date.today())
        assembly_names = assembly_process_names(self.db.conn, order_rows)
        order_progress = order_progress_index(tree_rows, part_summaries)

        series_values = sorted({r["series"] for r in order_rows})
        current = self.series_filter.currentText()
        self.series_filter.blockSignals(True)
        self.series_filter.clear()
        self.series_filter.addItem("すべて")
        self.series_filter.addItems(series_values)
        self.series_filter.setCurrentText(current if current in series_values else "すべて")
        self.series_filter.blockSignals(False)

        orders = {}
        bottlenecks = {}
        action_rows = []
        today = date.today().isoformat()

        for row in tree_rows:
            oid = row["order_id"]
            info = orders.setdefault(oid, {
                "order_id": oid, "series": row["series"], "production_no": row["production_no"],
                "delivery_user": row["delivery_user"] or "", "assembly_process": row["assembly_process"], "due_date": row["order_due_date"],
                "parts_completion_date": row["parts_completion_date"],
                "part_ids": set(), "progress": [], "proc_count": 0,
                "problems": 0, "late": 0, "causes": {},
            })
            if row["part_id"] is not None:
                info["part_ids"].add(row["part_id"])
            if row["procurement_id"] is None:
                continue
            info["proc_count"] += 1
            judgement, _color, problem = attention_judgement(actual_attention.get(row["procurement_id"]), self.procurement_judgement(row), row["procurement_id"] in completed_ids)
            if not problem:
                continue
            info["problems"] += 1
            if is_late(judgement):
                info["late"] += 1
            detail = row["processing_details"] or "（加工内容未設定）"
            info["causes"][detail] = info["causes"].get(detail, 0) + 1
            b = bottlenecks.setdefault(detail, {"total": 0, "unarranged": 0, "late": 0, "vendors": {}})
            b["total"] += 1
            if any(x in judgement.split(" / ") for x in ("未手配", "手配なし", "納期未設定")):
                b["unarranged"] += 1
            if is_late(judgement):
                b["late"] += 1
            vendor = row["vendor"] or "未設定"
            b["vendors"][vendor] = b["vendors"].get(vendor, 0) + 1
            priority = 2 if judgement == "目標超過" else 1 if is_late(judgement) or "工程停止" in judgement else 3
            action_rows.append((priority, row, judgement))

        assembly_actions = []
        for oid, info in orders.items():
            info["progress_value"] = order_progress[oid]
            fact = assembly_facts[oid]
            info["assembly"] = fact
            info["assembly_name"] = assembly_names[oid]
            if fact.alerts:
                info["problems"] += 1
                info["late"] += int(fact.late)
                assembly_actions.append((1 if fact.late else 2, info))
            info["assessment"], info["assessment_color"] = self.order_assessment(info)
            info["main_cause"] = max(info["causes"], key=info["causes"].get) if info["causes"] else "－"

        series_selected = self.series_filter.currentText()
        state_selected = self.state_filter.currentText()
        term = normalize_header(self.search.text())
        filtered_orders = []
        for info in orders.values():
            if series_selected != "すべて" and info["series"] != series_selected:
                continue
            if state_selected != "すべて" and info["assessment"] != state_selected:
                continue
            searchable = " ".join(str(info[k] or "") for k in ("series", "production_no", "assembly_process", "assembly_name", "main_cause"))
            searchable += " " + info["assembly"].state + " " + info["assembly"].warning
            if term and term not in normalize_header(searchable):
                # 手配側に検索語がある場合は残す。
                matching = any(
                    r["order_id"] == info["order_id"]
                    and term in normalize_header(" ".join(str(r[k] or "") for k in (
                        "part_no", "part_name", "processing_details", "vendor", "procurement_status"
                    ))) for r in tree_rows
                )
                if not matching:
                    continue
            filtered_orders.append(info)

        # カードは全体状態を表示する。
        all_infos = list(orders.values())
        self.card_labels["orders"].setText(str(len(all_infos)))
        self.card_labels["today_due"].setText(str(sum(1 for x in all_infos if x["due_date"] == today)))
        self.card_labels["today_issue"].setText(str(sum(
            1 for r in tree_rows if r["issue_date"] == today and r["procurement_status"] != "出庫済"
        )))
        self.card_labels["warning"].setText(str(sum(1 for x in all_infos if x["assessment"] == "要注意")))
        self.card_labels["late"].setText(str(sum(1 for x in all_infos if x["assessment"] == "遅延")))
        self.card_labels["unarranged"].setText(str(sum(
            1 for r in tree_rows if r["procurement_id"] and r["procurement_status"] == "未手配"
        )))

        self.card_labels["assembly_done"].setText(f"{assembly_total.completed}/{assembly_total.total}")
        self.card_labels["assembly_done"].setToolTip(assembly_total.text)
        self.card_labels["assembly_attention"].setText(str(len(assembly_actions)))

        # 機種別進捗。
        series_summary = {}
        for info in all_infos:
            s = series_summary.setdefault(info["series"], {"count": 0, "正常": 0, "要注意": 0, "遅延": 0, "progress": []})
            s["count"] += 1
            s[info["assessment"]] += 1
            s["progress"].append(info["progress_value"])
        self.series_table.setRowCount(len(series_summary))
        for i, (series, s) in enumerate(sorted(series_summary.items())):
            vals = [series, s["count"], s["正常"], s["要注意"], s["遅延"]]
            for c, value in enumerate(vals):
                self.series_table.setItem(i, c, QTableWidgetItem(str(value)))
            progress = aggregate_progress(s["progress"])
            self.series_table.setCellWidget(i, 5, self.make_progress_bar(progress))
            count = assembly_series[series]
            self.series_table.setItem(i, 6, QTableWidgetItem(count.text))
            self.series_table.setCellWidget(i, 7, self.make_progress_bar(count.percent))

        # 遅延原因上位。
        sorted_bottlenecks = sorted(bottlenecks.items(), key=lambda x: (-x[1]["total"], x[0]))[:10]
        self.bottleneck_table.setSortingEnabled(False)
        self.bottleneck_table.setRowCount(len(sorted_bottlenecks))
        for i, (detail, b) in enumerate(sorted_bottlenecks):
            main_vendor = max(b["vendors"], key=b["vendors"].get) if b["vendors"] else "－"
            vals = [detail, b["total"], b["unarranged"], b["late"], main_vendor]
            for c, value in enumerate(vals):
                item = QTableWidgetItem(str(value))
                if c in (1, 2, 3) and int(value) > 0:
                    item.setForeground(_mes_status_qcolor("red" if c == 3 else "darkorange"))
                if c == 0:
                    item.setData(Qt.UserRole, detail)
                self.bottleneck_table.setItem(i, c, item)

        self.bottleneck_table.setSortingEnabled(True)

        # 生産計画別進捗。
        self.order_table.setSortingEnabled(False)
        self.order_table.setRowCount(len(filtered_orders))
        for i, info in enumerate(sorted(filtered_orders, key=lambda x: (x["due_date"] or "9999", x["production_no"], x["assembly_process"]))):
            vals = [info["series"], info["production_no"], info.get("delivery_user", ""), info["assembly_process"], info["due_date"] or "",
                    info["parts_completion_date"] or "", len(info["part_ids"]), info["proc_count"]]
            for c, value in enumerate(vals):
                item = QTableWidgetItem(str(value))
                if c == 0:
                    item.setData(Qt.UserRole, info["order_id"])
                    item.setToolTip("ダブルクリックで組立実績へ")
                if c == 3:
                    item.setToolTip(info["assembly_name"])
                self.order_table.setItem(i, c, item)
            self.order_table.setCellWidget(i, 8, self.make_progress_bar(info["progress_value"]))
            state_item = QTableWidgetItem(info["assessment"])
            state_item.setForeground(_mes_status_qcolor(info["assessment_color"]))
            self.order_table.setItem(i, 11, state_item)
            self.order_table.setItem(i, 13, QTableWidgetItem(info["main_cause"]))
            fact = info["assembly"]
            cell = QTableWidgetItem(fact.state)
            color = {"完了":"green", "進行中":"darkorange", "保留":"purple"}.get(fact.state)
            if color:
                cell.setForeground(_mes_status_qcolor(color))
            self.order_table.setItem(i, 9, cell)
            self.order_table.setItem(i, 12, QTableWidgetItem(fact.finish))
            count = assembly_product[(info["series"], info["production_no"])]
            bar = self.make_progress_bar(count.percent)
            bar.setToolTip(f"組立完了工程数：{count.text}")
            self.order_table.setCellWidget(i, 10, bar)
            warning = QTableWidgetItem(fact.warning or "－")
            warning.setToolTip(fact.warning)
            if fact.alerts:
                warning.setForeground(_mes_status_qcolor("red" if fact.late else "darkorange"))
            self.order_table.setItem(i, 14, warning)
        self.order_table.setSortingEnabled(True)

        # 今日の要対応。手配と組立を同じ優先度・対応期限で並べる。
        visible_actions = []
        for priority, row, judgement in action_rows:
            info = orders[row["order_id"]]
            if series_selected != "すべて" and info["series"] != series_selected:
                continue
            searchable = " ".join(str(row[k] or "") for k in (
                "production_no", "delivery_user", "assembly_process", "part_no", "processing_details", "vendor", "procurement_status"
            ))
            if term and term not in normalize_header(searchable):
                continue
            vals = [row["production_no"], row["assembly_process"], row["part_no"] or "",
                    row["processing_details"] or "", row["vendor"] or "", row["procurement_due_date"] or "",
                    projected_status(row["procurement_type"], row["procurement_status"], row["procurement_id"] in completed_ids), judgement]
            visible_actions.append((priority, vals, int(row["procurement_id"]), "procurement"))
        for priority, info in assembly_actions:
            fact = info["assembly"]
            if series_selected != "すべて" and info["series"] != series_selected:
                continue
            searchable = " ".join((info["production_no"], info["series"], info["assembly_process"],
                                   info["assembly_name"], fact.state, fact.warning))
            if term and term not in normalize_header(searchable):
                continue
            vals = [info["production_no"], info["assembly_process"], "－", "組立：" + info["assembly_name"],
                    "－", fact.earliest_due, fact.state, fact.warning]
            visible_actions.append((priority, vals, info["order_id"], "assembly"))
        visible_actions.sort(key=lambda x: (x[0], x[1][5] or "9999", x[1][0], x[3], x[2]))
        action_display_total = len(visible_actions)
        visible_actions = visible_actions[:50]
        self.action_table.setSortingEnabled(False)
        self.action_table.setRowCount(len(visible_actions))
        for i, (priority, vals, key, kind) in enumerate(visible_actions):
            label = "至急" if priority == 1 else "高" if priority == 2 else "確認"
            for c, value in enumerate([label, *vals]):
                item = QTableWidgetItem(str(value))
                if c in (0, 8):
                    item.setForeground(_mes_status_qcolor("red" if priority == 1 else "darkorange"))
                    item.setToolTip(str(value))
                if c == 0:
                    item.setData(Qt.UserRole, key)
                    item.setData(Qt.UserRole+1, kind)
                self.action_table.setItem(i, c, item)
        self.action_table.setSortingEnabled(True)

        average = aggregate_progress(x["progress_value"] for x in all_infos)
        average_text = "未確定" if average is None else f"{average}%"
        self.summary.setText(
            f"通常手配進捗平均 {average_text} ／ 要対応工程 {len(action_rows)}件 ／ "
            f"組立要対応 {len(assembly_actions)}件 ／ 表示中の生産計画 {len(filtered_orders)}件 ／ "
            f"要対応一覧 {len(visible_actions)}/{action_display_total}件\n"
            f"組立：計画 {assembly_counts['計画']} ／ 進行中 {assembly_counts['進行中']} ／ "
            f"完了 {assembly_counts['完了']} ／ 保留 {assembly_counts['保留']} ／ "
            f"未展開 {assembly_counts['未展開']} ／ 未確認 {assembly_counts['未確認']}"
        )


class BottleneckDetailsDialog(QDialog):
    """加工内容別の集計を、その根拠となる全要対応手配工程へ展開する。"""

    def __init__(self, db: Database, processing_details: str, parent=None):
        super().__init__(parent)
        self.db = db
        self.processing_details = processing_details
        self.selected_procurement_id = None
        self.setWindowTitle(f"ボトルネック詳細：{processing_details}")
        self.resize(1160, 610)
        layout = QVBoxLayout(self)
        explanation = QLabel(
            f"加工内容：{processing_details}　｜　要対応の手配工程一覧（全製番・全組立工程）\n"
            "工程をダブルクリックすると、該当する製番・組立工程の要対応部品へ移動します。"
        )
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        self.table = QTableWidget()
        self.table.setColumnCount(10)
        self.table.setHorizontalHeaderLabels([
            "発注先", "加工内容", "判定", "製番", "組立工程", "品番", "部品名", "工程順", "手配納期", "状態"
        ])
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.cellDoubleClicked.connect(self.choose_procurement)
        layout.addWidget(self.table, 1)
        self.count_label = QLabel()
        layout.addWidget(self.count_label)
        close_button = QPushButton("閉じる")
        close_button.clicked.connect(self.reject)
        layout.addWidget(close_button)
        self.refresh()

    def refresh(self) -> None:
        # ダッシュボードの集計と同じ判定基準を再使用する。
        rows = []
        tree_rows = self.db.progress_tree_rows()
        actual_attention = attention_index(self.db.conn, (r["procurement_id"] for r in tree_rows), date.today())
        completed_ids = completed_procurement_ids(self.db.conn)
        for row in tree_rows:
            if row["procurement_id"] is None:
                continue
            detail = row["processing_details"] or "（加工内容未設定）"
            if detail != self.processing_details:
                continue
            judgement, _color, is_problem = attention_judgement(actual_attention.get(row["procurement_id"]), DashboardWidget.procurement_judgement(row), row["procurement_id"] in completed_ids)
            if is_problem:
                rows.append((row, judgement))
        rows.sort(key=lambda pair: (
            1 if pair[1] == "目標超過" else 0 if is_late(pair[1]) else 2,
            pair[0]["procurement_due_date"] or "9999",
            pair[0]["production_no"], pair[0]["assembly_process"]
        ))
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for index, (row, judgement) in enumerate(rows):
            vals = [
                row["vendor"] or "未設定", row["processing_details"] or "（加工内容未設定）",
                judgement, row["production_no"], row["assembly_process"],
                row["part_no"] or "", row["part_name"] or "",
                row["process_order"], row["procurement_due_date"] or "",
                projected_status(row["procurement_type"], row["procurement_status"], row["procurement_id"] in completed_ids)
            ]
            for column, value in enumerate(vals):
                item = QTableWidgetItem(str(value))
                if column == 0:
                    item.setData(Qt.UserRole, int(row["procurement_id"]))
                if column == 2:
                    item.setForeground(_mes_status_qcolor("red" if is_late(judgement) else "darkorange"))
                self.table.setItem(index, column, item)
        self.table.setSortingEnabled(True)
        self.count_label.setText(f"要対応工程 {len(rows)}件（工程単位で集計）")

    def choose_procurement(self, row_index: int, _column: int) -> None:
        item = self.table.item(row_index, 0)
        if item is None or item.data(Qt.UserRole) is None:
            return
        self.selected_procurement_id = int(item.data(Qt.UserRole))
        self.accept()


class DataManagementDialog(QDialog):
    """タブ単位の一括アーカイブ・クリア・復帰を行う共通画面。"""

    def __init__(self, db: Database, default_scope: str = "orders", parent=None):
        super().__init__(parent)
        self.db = db
        self.setWindowTitle("一括データ管理")
        self.resize(760, 520)
        root = QVBoxLayout(self)

        info = QLabel(
            "アーカイブは対象データを復帰可能な状態で保存してから一覧を空にします。\n"
            "一括クリアは復帰できません。復帰時は同じ対象範囲の現在データをアーカイブ時点の内容で置換します。"
        )
        info.setWordWrap(True)
        info.setStyleSheet("padding:8px; background:#fff4ce; color:#4b3710; border:1px solid #d6b656;")
        root.addWidget(info)

        top = QHBoxLayout()
        top.addWidget(QLabel("対象"))
        self.scope = QComboBox()
        for key, label in db.ARCHIVE_SCOPES.items():
            self.scope.addItem(label, key)
        idx = self.scope.findData(default_scope)
        if idx >= 0:
            self.scope.setCurrentIndex(idx)
        self.label = QLineEdit()
        self.label.setPlaceholderText("アーカイブ名（任意。例：2026年8月締め）")
        top.addWidget(self.scope, 2)
        top.addWidget(self.label, 3)
        root.addLayout(top)

        actions = QHBoxLayout()
        archive_btn = QPushButton("アーカイブして空にする")
        clear_btn = QPushButton("一括クリア")
        restore_btn = QPushButton("選択アーカイブを復帰")
        refresh_btn = QPushButton("履歴更新")
        archive_btn.setStyleSheet("font-weight:bold;")
        clear_btn.setStyleSheet("color:#bd7954;")
        actions.addWidget(archive_btn)
        actions.addWidget(clear_btn)
        actions.addStretch()
        actions.addWidget(restore_btn)
        actions.addWidget(refresh_btn)
        root.addLayout(actions)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["ID", "対象", "アーカイブ名", "保存日時", "件数", "最終復帰日時"])
        self.table.setColumnHidden(0, True)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.table, 1)

        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(self.reject)
        root.addWidget(close)

        self.scope.currentIndexChanged.connect(self.refresh)
        archive_btn.clicked.connect(self.archive_current)
        clear_btn.clicked.connect(self.clear_current)
        restore_btn.clicked.connect(self.restore_selected)
        refresh_btn.clicked.connect(self.refresh)
        self.refresh()

    def current_scope(self) -> str:
        return str(self.scope.currentData())

    def refresh(self):
        rows = self.db.list_archives(self.current_scope())
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            vals = [
                row["id"],
                self.db.ARCHIVE_SCOPES.get(row["scope"], row["scope"]),
                row["label"],
                row["archived_at"].replace("T", " "),
                row["record_count"],
                (row["restored_at"] or "").replace("T", " "),
            ]
            for c, value in enumerate(vals):
                item = QTableWidgetItem(str(value))
                if c == 0:
                    item.setData(Qt.UserRole, int(row["id"]))
                self.table.setItem(i, c, item)
        if rows:
            self.table.selectRow(0)

    def archive_current(self):
        scope = self.current_scope()
        name = self.db.ARCHIVE_SCOPES[scope]
        answer = QMessageBox.question(
            self,
            "一括アーカイブ確認",
            f"「{name}」の全データをアーカイブへ保存し、現在の一覧を空にしますか？\n\n"
            "復帰するときは、対象範囲の現在データがアーカイブ内容で置き換わります。",
        )
        if answer != QMessageBox.Yes:
            return
        try:
            archive_id, count = self.db.archive_scope(scope, self.label.text())
        except (ValueError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "アーカイブできません", str(exc)); return
        if not archive_id:
            QMessageBox.information(self, "一括アーカイブ", "対象データは0件でした。")
            return
        QMessageBox.information(self, "一括アーカイブ", f"{count}件をアーカイブしました。\nアーカイブID: {archive_id}")
        self.label.clear()
        self.refresh()
        self.accept()

    def clear_current(self):
        scope = self.current_scope()
        name = self.db.ARCHIVE_SCOPES[scope]
        detail = ""
        if scope == "procurements":
            from procurement_cleanup import cleanup_counts
            detail = "\n" + "\n".join(f"{label}: {count}件" for label, count in cleanup_counts(self.db.conn).items()) + "\nまとめ手配の取消・構成変更履歴も削除します。生産計画・部品表は維持します。\n"
        text, ok = QInputDialog.getText(
            self,
            "一括クリア確認",
            f"「{name}」を復帰不能な状態で一括削除します。{detail}\n実行するには「クリア」と入力してください。",
        )
        if not ok or text.strip() != "クリア":
            return
        try:
            count = self.db.clear_scope(scope)
        except (ValueError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "クリアできません", str(exc)); return
        QMessageBox.information(self, "一括クリア", f"{count}件を削除しました。")
        self.accept()

    def selected_archive_id(self) -> int | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        return int(item.text()) if item else None

    def restore_selected(self):
        archive_id = self.selected_archive_id()
        if archive_id is None:
            QMessageBox.information(self, "アーカイブ復帰", "復帰するアーカイブを選択してください。")
            return
        answer = QMessageBox.warning(
            self,
            "アーカイブ復帰確認",
            "復帰すると、同じ対象範囲の現在データは削除され、選択したアーカイブ時点の内容に置き換わります。\n\n実行しますか？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        try:
            scope, count = self.db.restore_archive(archive_id)
        except Exception as exc:
            QMessageBox.critical(self, "復帰エラー", str(exc))
            return
        QMessageBox.information(self, "アーカイブ復帰", f"{self.db.ARCHIVE_SCOPES.get(scope, scope)}を復帰しました。\n保存件数: {count}件")
        self.refresh()
        self.accept()


def open_data_management(parent: QWidget, db: Database, on_change, scope: str):
    dlg = DataManagementDialog(db, scope, parent)
    if dlg.exec():
        on_change()


def assembly_process_names(conn, rows):
    """生産計画と組立実績で同じ組立工程名称を使用する。"""
    linked = {int(r[0]): str(r[1]) for r in conn.execute("""
        SELECT l.production_order_id, m.process_name
        FROM assembly_plan_master_links l
        JOIN assembly_process_masters m ON m.id = l.master_id
    """)}
    masters = {(str(m["series"]), format_assembly_master_id(m["id"])): str(m["process_name"])
               for m in conn.execute("SELECT id, series, process_name FROM assembly_process_masters")}
    return {int(r["id"]): (linked.get(int(r["id"]))
            or masters.get((str(r["series"]), str(r["assembly_process"])))
            or r["assembly_process"] or "（未展開）") for r in rows}


class OrdersWidget(QWidget):
    def __init__(self, db: Database, on_change):
        super().__init__()
        self.db = db
        self.on_change = on_change
        root = QVBoxLayout(self)

        controls = QHBoxLayout()
        add_btn = QPushButton("新規登録")
        edit_btn = QPushButton("編集")
        delete_btn = QPushButton("削除")
        import_btn = QPushButton("CSV / Excel取り込み")
        paste_btn = QPushButton("Excel貼り付け")
        _mes_action_button(paste_btn, "primary")
        bulk_btn = QPushButton("一括アーカイブ／クリア")
        refresh_btn = QPushButton("更新")
        expand_btn = QPushButton("組立工程マスタから展開")
        schedule_btn = QPushButton("組立日程の試算")
        for button, kind in ((add_btn, "primary"), (edit_btn, "normal"),
                             (expand_btn, "primary"), (schedule_btn, "normal"),
                             (delete_btn, "danger"), (import_btn, "primary"),
                             (bulk_btn, "danger"), (refresh_btn, "normal")):
            _mes_action_button(button, kind)
        root.addWidget(_mes_action_heading("生産計画の操作"))
        controls.addWidget(add_btn)
        controls.addWidget(edit_btn)
        controls.addWidget(delete_btn)
        controls.addWidget(import_btn); controls.addWidget(paste_btn)
        controls.addWidget(expand_btn)
        controls.addWidget(schedule_btn)
        controls.addWidget(bulk_btn)
        controls.addStretch()
        controls.addWidget(refresh_btn)
        root.addLayout(controls)

        filter_box = QGroupBox("検索・絞り込み")
        filter_layout = QHBoxLayout(filter_box)
        self.search = QLineEdit()
        self.search.setPlaceholderText("機種・製番・納入先ユーザー・組立工程ID・組立工程名などを検索")
        self.match_mode = QComboBox()
        self.match_mode.addItems(["部分一致", "完全一致"])
        self.state_filter = QComboBox()
        self.state_filter.addItem("状態: すべて")
        self.state_filter.addItems(ORDER_STATES)
        clear_filter_btn = _mes_action_button(QPushButton("解除"))
        filter_layout.addWidget(QLabel("検索"))
        filter_layout.addWidget(self.search, 1)
        filter_layout.addWidget(self.match_mode)
        filter_layout.addWidget(self.state_filter)
        filter_layout.addWidget(clear_filter_btn)
        root.addWidget(filter_box)

        self.table = QTableWidget()
        self.table.setColumnCount(13)
        self.table.setHorizontalHeaderLabels(
            ["ID", "機種", "製番", "納入先ユーザー", "顧客納期", "組立工程ID", "組立工程名", "部品集結日", "部品出庫開始日", "部品出庫完了日", "状態", "組立開始日", "組立完了予定日"]
        )
        self.table.setColumnHidden(0, True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        root.addWidget(self.table)

        add_btn.clicked.connect(self.add_order)
        edit_btn.clicked.connect(self.edit_order)
        delete_btn.clicked.connect(self.delete_order)
        import_btn.clicked.connect(self.import_file); paste_btn.clicked.connect(lambda: self.import_file(paste=True))
        expand_btn.clicked.connect(self.expand_from_assembly_master)
        schedule_btn.clicked.connect(self.choose_assembly_schedule_scope)
        bulk_btn.clicked.connect(lambda: open_data_management(self, self.db, self.on_change, "orders"))
        refresh_btn.clicked.connect(self.refresh)
        self.search.textChanged.connect(self.apply_filters)
        self.match_mode.currentTextChanged.connect(self.apply_filters)
        self.state_filter.currentTextChanged.connect(self.apply_filters)
        clear_filter_btn.clicked.connect(self.clear_filters)
        self.table.doubleClicked.connect(self.edit_order)

    def clear_filters(self):
        self.search.clear()
        self.match_mode.setCurrentText("部分一致")
        self.state_filter.setCurrentIndex(0)

    def apply_filters(self):
        term = normalize_header(self.search.text())
        exact = self.match_mode.currentText() == "完全一致"
        state = self.state_filter.currentText().replace("状態: ", "")
        for row in range(self.table.rowCount()):
            values = [self.table.item(row, c).text() if self.table.item(row, c) else "" for c in range(1, self.table.columnCount())]
            normalized = [normalize_header(v) for v in values]
            text_ok = not term or (any(v == term for v in normalized) if exact else any(term in v for v in normalized))
            row_state = self.table.item(row, 10).text() if self.table.item(row, 10) else ""
            state_ok = state == "すべて" or row_state == state
            self.table.setRowHidden(row, not (text_ok and state_ok))

    def selected_id(self) -> int | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        return int(self.table.item(row, 0).text())

    def refresh(self):
        rows = self.db.list_orders()
        process_names = assembly_process_names(self.db.conn, rows)
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            process_name = process_names[int(r["id"])]
            vals = [
                r["id"], r["series"], r["production_no"], r["delivery_user"] or "", r["due_date"] or "",
                r["assembly_process"] or "", process_name, r["parts_completion_date"] or "",
                r["parts_issue_start_date"] or "", r["parts_issue_end_date"] or "",
                r["state"], r["assembly_start_date"] or "", r["assembly_finish_date"] or ""
            ]
            for c, v in enumerate(vals):
                self.table.setItem(i, c, QTableWidgetItem(str(v)))
        self.apply_filters()

    def add_order(self):
        dlg = OrderDialog(self)
        if dlg.exec():
            try:
                self.db.save_order(dlg.data())
            except (ValueError, sqlite3.Error) as exc:
                QMessageBox.warning(self, "登録エラー", str(exc))
                return
            self.refresh()
            self.on_change()

    def edit_order(self):
        order_id = self.selected_id()
        if order_id is None:
            QMessageBox.information(self, "選択", "編集する製番を選択してください。")
            return
        row = self.db.get_order(order_id)
        dlg = OrderDialog(self, row)
        if dlg.exec():
            if dlg.data()['series'] != row['series']:
                if QMessageBox.question(self, '機種変更', '機種と工程の対応を変更します。既存日程は自動再計算されません。入力内容を確認しましたか？', QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                    return
            if dlg.data()['production_no'] != row['production_no']:
                if QMessageBox.question(self, "製番変更", "同じ製番の全組立工程の製番を変更します。関連する部品・手配は維持します。実行しますか？", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                    return
            try:
                self.db.save_order(dlg.data(), order_id, preserve_state=True)
            except (ValueError, sqlite3.Error) as exc:
                QMessageBox.warning(self, "更新エラー", str(exc))
                return
            self.refresh()
            self.on_change()

    def choose_assembly_schedule_scope(self):
        choices = ["全製番（一括試算）", "現在選択している製番（個別試算）"]
        scope, ok = QInputDialog.getItem(self, "組立日程の試算", "対象範囲", choices, 1 if self.selected_id() is not None else 0, False)
        if not ok:
            return
        if scope == choices[1]:
            self.preview_assembly_dates()
        else:
            self.preview_bulk_assembly_dates()

    def preview_bulk_assembly_dates(self):
        try:
            plans = preview_bulk_assembly_schedule(self.db.conn)
        except (AssemblyExpansionError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "一括試算", str(exc)); return
        if not plans:
            QMessageBox.information(self, "一括試算", "対象製番がありません。"); return
        dlg = QDialog(self); dlg.setWindowTitle("組立日程の一括試算・反映"); dlg.resize(1250, 700)
        layout = QVBoxLayout(dlg)
        note = QLabel("全製番を対象に、各製番の既存最終工程完了予定日（なければ一致する顧客納期）と登録済みマスタ設定で逆算します。未設定・不一致は個別試算で修正してください。試算だけではDBを変更しません。顧客納期・マスタ・手配・実績は保持します。")
        note.setWordWrap(True); layout.addWidget(note)
        controls = QHBoxLayout(); all_btn = QPushButton("変更可能な全件を選択"); clear_btn = QPushButton("全選択解除")
        controls.addWidget(all_btn); controls.addWidget(clear_btn); controls.addStretch(); layout.addLayout(controls)
        table = QTableWidget(len(plans), 6)
        table.setHorizontalHeaderLabels(["反映", "製番", "基準納期", "工程数", "判定", "理由"])
        table.setEditTriggers(QAbstractItemView.NoEditTriggers); table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents); table.horizontalHeader().setStretchLastSection(True)
        boxes = []
        for i, p in enumerate(plans):
            changed = any(r['dates'] != r['old_dates'] or r['due'] != r['old_finish'] for r in p['plan'])
            eligible = not p['error'] and changed
            box = QCheckBox(); box.setEnabled(eligible); box.setChecked(eligible); boxes.append(box); table.setCellWidget(i, 0, box)
            vals = [p['number'], p['final_due'] or '', len(p['plan']), '要対応' if p['error'] else '反映可能' if changed else '変更なし', p['error']]
            for j, value in enumerate(vals, 1): table.setItem(i, j, QTableWidgetItem(str(value)))
        layout.addWidget(table)
        detail = QTableWidget(0, 6); detail.setHorizontalHeaderLabels(["工程名", "組立完了予定", "部品集結", "出庫開始", "出庫完了", "組立開始"])
        detail.setEditTriggers(QAbstractItemView.NoEditTriggers); detail.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        layout.addWidget(detail)
        def show_detail(*_):
            i = table.currentRow(); rows = plans[i]['plan'] if 0 <= i < len(plans) else []
            detail.setRowCount(len(rows))
            for k, r in enumerate(rows):
                detail.setItem(k, 0, QTableWidgetItem(r['name']))
                for j, (old, new) in enumerate(zip((r['old_finish'], *r['old_dates']), (r['due'], *r['dates'])), 1):
                    item = QTableWidgetItem(f"{old or '未設定'} → {new}")
                    if old != new:
                        item.setBackground(QColor("#dbeafe")); item.setForeground(QColor("#172554"))
                    detail.setItem(k, j, item)
        table.currentCellChanged.connect(show_detail); table.selectRow(0); show_detail()
        all_btn.clicked.connect(lambda: [b.setChecked(b.isEnabled()) for b in boxes]); clear_btn.clicked.connect(lambda: [b.setChecked(False) for b in boxes])
        buttons = QDialogButtonBox(QDialogButtonBox.Close); apply_btn = buttons.addButton("選択製番を反映", QDialogButtonBox.AcceptRole)
        buttons.rejected.connect(dlg.reject); layout.addWidget(buttons)
        def apply():
            selected = [p for p,b in zip(plans, boxes) if b.isChecked() and b.isEnabled()]
            if not selected:
                QMessageBox.information(dlg, "一括反映", "反映対象を選択してください。"); return
            if QMessageBox.question(dlg, "反映確認", f"{len(selected)}製番の内部予定日を更新します。既存予定日も変更対象です。実行しますか？", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            try:
                count = apply_bulk_assembly_schedule(self.db.conn, selected)
            except (AssemblyExpansionError, sqlite3.Error) as exc:
                QMessageBox.warning(dlg, "一括反映エラー", str(exc)); return
            dlg.accept(); self.refresh(); self.on_change()
            QMessageBox.information(self, "反映完了", f"{len(selected)}製番・{count}工程の予定日を更新しました。")
        apply_btn.clicked.connect(apply)
        dlg.exec()

    def preview_assembly_dates(self):
        order_id = self.selected_id()
        if order_id is None:
            QMessageBox.information(self, "組立日程の試算", "対象製番の生産計画を1行選択してください。")
            return
        try:
            production_no, existing_due = preview_assembly_schedule(self.db.conn, order_id)
            _, _, masters = schedule_context(self.db.conn, order_id)
            final_due = choose_assembly_finish_date(self, production_no, existing_due)
            if final_due is None:
                return
            config = QDialog(self)
            config.setWindowTitle("工程別日程設定")
            config.resize(900, 350)
            form = QVBoxLayout(config)
            form.addWidget(QLabel("稼働日（自社標準カレンダー）。日数は数字を直接入力、または上下ボタンで1日ずつ変更できます。\n未設定は日数を指定してください。登録済み値の変更は今回だけに適用します。"))
            inputs = QTableWidget(len(masters), 5)
            inputs.setHorizontalHeaderLabels(["工程名", "組立LT", "集結→出庫", "出庫LT", "出庫→組立"])
            editors = {}
            for i,m in enumerate(masters):
                for j,v in enumerate((m['process_name'], m['lead_time_days'])):
                    item = QTableWidgetItem(str(v))
                    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                    inputs.setItem(i,j,item)
                editors[m['id']] = []
                for j,k in enumerate(SETTINGS,2):
                    spin = QSpinBox()
                    spin.setRange(-1,3650)
                    spin.setSpecialValueText("未設定")
                    spin.setReadOnly(False)
                    spin.setButtonSymbols(QSpinBox.UpDownArrows)
                    spin.setSingleStep(1)
                    spin.setMinimumHeight(34)
                    spin.setValue(m[k] if m[k] is not None else -1)
                    inputs.setCellWidget(i,j,spin)
                    editors[m['id']].append(spin)
            copy_bar = QHBoxLayout()
            copy_bar.addWidget(QLabel("コピー元工程"))
            source = QComboBox()
            for m in masters:
                source.addItem(f"{m['process_order']} / {m['process_name']}", m['id'])
            copy_bar.addWidget(source, 1)
            copy_button = QPushButton("全工程にコピー")
            copy_button.setMinimumHeight(34)
            def copy_settings():
                source_editors = editors[source.currentData()]
                for w in source_editors:
                    w.interpretText()
                values = [w.value() for w in source_editors]
                if any(v < 0 for v in values):
                    QMessageBox.warning(config, "日程設定", "コピー元の3項目をすべて設定してください。0日も指定できます。")
                    return
                for ws in editors.values():
                    for w, v in zip(ws, values):
                        w.setValue(v)
            copy_button.clicked.connect(copy_settings)
            copy_bar.addWidget(copy_button)
            form.addLayout(copy_bar)
            form.addWidget(QLabel("コピー対象は集結→出庫・出庫LT・出庫→組立の3項目です。コピー後も個別編集できます。"))
            inputs.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
            inputs.verticalHeader().setDefaultSectionSize(42)
            form.addWidget(inputs)
            save = QCheckBox("未登録の日程設定をマスタにも登録する（確定時のみ）")
            save.setChecked(True)
            form.addWidget(save)
            buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            def validate():
                if any(w.value()<0 for ws in editors.values() for w in ws):
                    QMessageBox.warning(config,"日程設定","未設定の日数を入力してください。0日も指定できます。")
                    return
                config.accept()
            buttons.accepted.connect(validate)
            buttons.rejected.connect(config.reject)
            form.addWidget(buttons)
            if not config.exec():
                return
            settings = {mid: tuple(w.value() for w in ws) for mid,ws in editors.items()}
            plan = preview_assembly_schedule(self.db.conn, order_id, final_due, settings)
        except (AssemblyExpansionError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "組立日程の試算", str(exc))
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(f"組立日程の試算 / {production_no}")
        dlg.resize(1150, 480)
        layout = QVBoxLayout(dlg)
        layout.addWidget(QLabel(f"稼働日・開始日と終了日を含む。出庫LT0日は同日扱い。\n指定最終工程納期：{final_due}（非稼働日は直前稼働日へ前倒し）\n顧客納期は保持。確定すると集結・出庫開始・出庫完了・組立開始・組立完了予定日を更新します。"))
        table = QTableWidget(len(plan), 7)
        table.setHorizontalHeaderLabels(["工程名", "LT", "組立完了予定日", "部品集結", "出庫開始", "出庫完了", "組立開始"])
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        for i,r in enumerate(plan):
            for j,v in enumerate([r['name'], r['lt'], r['due'], *r['dates']]):
                if j >= 2:
                    previous = r['old_finish'] if j == 2 else r['old_dates'][j-3]
                    old = previous or '未設定'
                    item = QTableWidgetItem(f"{old} → {v}")
                    if previous != v:
                        item.setBackground(QColor("#dbeafe"))
                        item.setForeground(QColor("#172554"))
                else:
                    item = QTableWidgetItem(str(v))
                table.setItem(i,j,item)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        layout.addWidget(table)
        layout.addWidget(QLabel("未登録マスタの登録：" + ("する" if save.isChecked() else "しない")))
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        apply_btn = buttons.addButton("生産計画へ反映", QDialogButtonBox.AcceptRole)
        apply_btn.clicked.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        layout.addWidget(buttons)
        if not dlg.exec():
            return
        if QMessageBox.question(self,"反映確認", "表示された5種類の予定日を更新します。既存予定日も変更対象です。顧客納期は保持します。実行しますか？", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            apply_assembly_schedule(self.db.conn, order_id, final_due, settings, plan, save.isChecked())
        except (AssemblyExpansionError, sqlite3.Error) as exc:
            QMessageBox.warning(self,"反映エラー",str(exc))
            return
        self.refresh()
        self.on_change()
        QMessageBox.information(self,"反映完了",f"{len(plan)}工程の予定日を反映しました。顧客納期は変更していません。")

    def expand_from_assembly_master(self):
        numbers = sorted({r['production_no'] for r in self.db.list_orders()})
        if not numbers:
            QMessageBox.information(self, "組立工程展開", "対象製番がありません。")
            return
        order_id = self.selected_id()
        current_row = self.db.get_order(order_id) if order_id is not None else None
        current = current_row['production_no'] if current_row is not None else None
        choices = ["全製番（すべて）"]
        if current in numbers:
            choices.append(f"現在選択している製番（{current}）")
        choice, ok = QInputDialog.getItem(self, "組立工程マスタから展開", "対象製番", choices, 0, False)
        if not ok: return
        targets = numbers if choice == choices[0] else [current]
        assignments = {}
        dlg = QDialog(self); dlg.setWindowTitle("組立工程マスタの一括展開"); dlg.resize(1050, 620)
        layout = QVBoxLayout(dlg)
        note = QLabel("通常：不足工程のみ追加。既存の組立工程・日程・部品表は維持します。未対応の既存工程は対応先を明示してください。")
        note.setWordWrap(True); layout.addWidget(note)
        force = QCheckBox("強制再展開（既存の組立予定日を初期化し、不足工程を追加）")
        layout.addWidget(force)
        controls = QHBoxLayout(); all_btn = QPushButton("展開可能な全件を選択"); clear = QPushButton("全選択解除"); mapping = QPushButton("選択製番の既存工程を対応付け")
        for b in (all_btn,clear,mapping): controls.addWidget(b)
        controls.addStretch(); layout.addLayout(controls)
        table = QTableWidget(len(targets), 7); table.setHorizontalHeaderLabels(["適用","製番","機種","既存工程数","追加工程数","判定","理由"])
        table.setEditTriggers(QAbstractItemView.NoEditTriggers); table.setSelectionBehavior(QTableWidget.SelectRows); table.setSelectionMode(QTableWidget.SingleSelection)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive); table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(table)
        detail = QLabel(); detail.setWordWrap(True); layout.addWidget(detail)
        plans = []; boxes = []
        def populate(*_):
            plans.clear(); boxes.clear(); table.clearContents()
            for i,n in enumerate(targets):
                try:
                    p = preview_bulk_assembly(self.db.conn,n,force.isChecked(),assignments.get(n)); plans.append(p)
                    eligible = not p['unknown'] and (bool(p['missing']) or p['mapped'] != p['links'] or force.isChecked())
                    status = "要対応" if p['unknown'] else "強制再展開" if force.isChecked() else "展開可能" if eligible else "展開済み"
                    reason = "未対応工程: "+", ".join(r['assembly_process'] for r in p['unknown']) if p['unknown'] else "組立予定日初期化・部品表維持" if force.isChecked() else "既存維持・不足分追加"
                    if not p['rows'][0]['assembly_process']:
                        reason = "未展開行を先頭工程へ変更し、残りの工程を追加"
                    vals = [n,p['rows'][0]['series'],sum(bool(r['assembly_process']) for r in p['rows']),len(p['missing']),status,reason]
                except (AssemblyExpansionError,sqlite3.Error) as e:
                    plans.append(None); eligible=False; vals=[n,"—","—","—","対象外",str(e)]
                check=QCheckBox(); check.setEnabled(eligible); check.setChecked(eligible and not force.isChecked()); boxes.append(check); table.setCellWidget(i,0,check)
                for j,v in enumerate(vals,1): table.setItem(i,j,QTableWidgetItem(str(v)))
            note.setText("強制：組立内部予定日5項目を初期化します。顧客納期・部品表・手配・実績・工程IDは維持します。" if force.isChecked() else "通常：不足工程のみ追加。既存工程・日程・部品表を維持します。")
            show_detail()
        def show_detail(*_):
            i=table.currentRow(); p=plans[i] if 0<=i<len(plans) else None
            detail.setText("追加工程："+" / ".join(f"{format_assembly_master_id(m['id'])} {m['process_name']} (LT {m['lead_time_days']}日)" for m in p['missing']) if p else "")
        def map_rows():
            i=table.currentRow()
            if i<0 or plans[i] is None: return
            p=plans[i]; chosen=dict(assignments.get(p['number'],{})); used=set(p['mapped'].values())
            for r in p['unknown']:
                candidates=[m for m in p['masters'] if m['id'] not in used]
                if not candidates:
                    QMessageBox.warning(dlg,"対応付け","未対応工程に割り当てられるマスタがありません。既存行を個別確認してください。")
                    return
                labels=[f"{format_assembly_master_id(m['id'])} / {m['process_name']}" for m in candidates]
                value,ok=QInputDialog.getItem(dlg,"既存工程の対応付け",f"{p['number']} / {r['assembly_process']} の対応先（部品表は維持）",labels,0,False)
                if not ok: return
                mid=candidates[labels.index(value)]['id']; chosen[r['id']]=mid; used.add(mid)
            assignments[p['number']]=chosen; populate()
        all_btn.clicked.connect(lambda: [b.setChecked(b.isEnabled()) for b in boxes]); clear.clicked.connect(lambda: [b.setChecked(False) for b in boxes]); mapping.clicked.connect(map_rows)
        force.toggled.connect(populate); table.currentCellChanged.connect(show_detail)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel); buttons.button(QDialogButtonBox.Ok).setText("選択製番を一括展開")
        layout.addWidget(buttons); buttons.rejected.connect(dlg.reject)
        def execute():
            selected=[p for p,b in zip(plans,boxes) if p is not None and b.isEnabled() and b.isChecked()]
            if not selected:
                QMessageBox.information(dlg,"対象選択","展開対象を選択してください。"); return
            text="\n".join(f"{p['number']}：追加 {len(p['missing'])}工程 / 既存 {sum(bool(r['assembly_process']) for r in p['rows'])}工程" + (" / 未展開行を先頭工程へ変更" if not p['rows'][0]['assembly_process'] else "") for p in selected)
            if QMessageBox.question(dlg,"展開内容確認",text+"\n実行しますか？",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes: return
            if force.isChecked():
                if QMessageBox.warning(dlg,"強制再展開の最終確認","選択製番の組立内部予定日5項目を消去します。部品表・手配・実績は保持されますが、日程の再試算が必要です。\n本当に実行しますか？",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes: return
            try: created,linked,reset=apply_bulk_assembly(self.db.conn,selected,assignments)
            except (AssemblyExpansionError,sqlite3.Error) as e:
                QMessageBox.warning(dlg,"展開エラー",str(e)); return
            self.refresh(); self.on_change(); QMessageBox.information(dlg,"展開完了",f"追加 {created}工程 / 対応付け {linked}工程 / 予定日初期化 {reset}工程"); dlg.accept()
        buttons.accepted.connect(execute); populate(); dlg.exec()

    def expand_from_assembly_master_legacy(self):
        """既存生産計画の一行を起点に、未登録の標準組立工程を追加する。"""
        order_id = self.selected_id()
        if order_id is None:
            QMessageBox.information(self, "対象選択", "まず対象製番の生産計画を1行選択してください。")
            return
        try:
            anchor, rows, masters, links = preview_assembly_plan(self.db.conn, order_id)
        except AssemblyExpansionError as exc:
            QMessageBox.warning(self, "組立工程マスタ適用", str(exc))
            return
        available = [m for m in masters if m['id'] not in set(links.values())]
        if order_id in links:
            selected_master = links[order_id]
            candidates = [m for m in masters if m['id'] == selected_master]
            if not candidates:
                QMessageBox.warning(self, "組立工程マスタ適用", "既存行の対応先が現在の機種マスタにありません。")
                return
            m = candidates[0]
            text = f"{format_assembly_master_id(m['id'])} / 工程順{m['process_order']} / {m['process_name']} / LT {m['lead_time_days']}日（対応済み）"
        else:
            if not available:
                QMessageBox.warning(self, "組立工程マスタ適用", "対応可能な未割当の工程マスタがありません。")
                return
            choices = [f"{format_assembly_master_id(m['id'])} / 工程順{m['process_order']} / {m['process_name']} / LT {m['lead_time_days']}日" for m in available]
            text, ok = QInputDialog.getItem(
                self, "既存行とマスタの対応",
                f"製番 {anchor['production_no']} / 現在の組立工程 {anchor['assembly_process']}\n"
                "選択中の生産計画が、どの組立工程マスタに対応するか指定してください。\n"
                "既存行の内容・日付・部品表は変更しません。", choices, 0, False)
            if not ok:
                return
            selected_master = available[choices.index(text)]['id']
        # 全工程を適用対象として表示する。個別工程の選択は旧行の対応確認だけ。
        assigned = set(links.values()) | {selected_master}
        master_ids = {m['id'] for m in masters}
        if not assigned <= master_ids or any(r['id'] != order_id and r['id'] not in links for r in rows):
            QMessageBox.warning(self, "組立工程マスタ適用", "未対応または別機種の既存工程があります。既存行との対応を整理してください。")
            return
        planned = [m for m in masters if m['id'] not in assigned]
        try:
            customer_due = resolve_customer_due_date(rows) if planned else None
        except AssemblyExpansionError as exc:
            QMessageBox.warning(self, "組立工程マスタ適用", str(exc))
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("組立工程マスタから展開")
        dlg.resize(780, 380)
        layout = QVBoxLayout(dlg)
        layout.addWidget(QLabel(f"機種：{anchor['series']}　製番：{anchor['production_no']}"))
        layout.addWidget(QLabel(f"適用対象：全{len(masters)}工程　既存：{len(assigned)}件　追加：{len(planned)}件"))
        table = QTableWidget(len(masters), 5, dlg)
        table.setHorizontalHeaderLabels(["工程ID", "工程順", "工程名", "標準LT", "処理"])
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionMode(QAbstractItemView.NoSelection)
        for i, m in enumerate(masters):
            status = "維持" if m['id'] in assigned else "追加"
            if order_id not in links and m['id'] == selected_master:
                status = "維持（対応付け）"
            values = [format_assembly_master_id(m['id']), m['process_order'], m['process_name'], f"{m['lead_time_days']}日", status]
            for j, value in enumerate(values):
                table.setItem(i, j, QTableWidgetItem(str(value)))
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        layout.addWidget(table)
        if planned:
            layout.addWidget(QLabel(f"追加工程の顧客納期：{customer_due or '未設定'}"))
        layout.addWidget(QLabel("全工程を一括適用します。既存行・日付・部品表は上書きしません。\n追加工程の内部予定日は未設定です。"))
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("展開実行")
        buttons.button(QDialogButtonBox.Cancel).setText("キャンセル")
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        layout.addWidget(buttons)
        if not dlg.exec():
            return
        try:
            count = expand_assembly_plan(self.db.conn, order_id, selected_master)
        except (AssemblyExpansionError, sqlite3.IntegrityError) as exc:
            QMessageBox.warning(self, "組立工程マスタ適用エラー", str(exc))
            return
        self.on_change()
        QMessageBox.information(self, "組立工程マスタ適用", f"不足工程を {count} 件追加しました。\n既存行と既存日付は変更していません。")

    def import_file(self, *, paste=False):
        labels = {
            "series": "機種", "production_no": "製番",
            "delivery_user": "納入先ユーザー", "due_date": "顧客納期", "assembly_process": "組立工程ID",
            "parts_completion_date": "部品集結日",
            "parts_issue_start_date": "部品出庫開始日",
            "parts_issue_end_date": "部品出庫完了日",
            "assembly_start_date": "組立開始日", "assembly_finish_date": "組立完了予定日", "witness_date": "立会日",
            "shipping_date": "出荷予定日", "priority": "優先度",
            "state": "状態", "notes": "備考",
        }
        try:
            data = read_entry_source(self, "生産計画", labels, ORDER_HEADER_ALIASES, ("生産計画",), paste=paste)
        except Exception as exc:
            QMessageBox.critical(self, "読込エラー", str(exc)); return
        if data is None: return
        dlg = ImportDialog(
            data, labels, ORDER_HEADER_ALIASES, {"series", "production_no"},
            "生産計画 列対応", self
        )
        if not dlg.exec():
            return
        added, updated, errors = self.db.upsert_order_rows(dlg.mapped_rows(), data.source_file)
        message = f"追加 {added}件、更新 {updated}件を取り込みました。"
        if errors:
            message += f"\n\n警告: {len(errors)}件\n" + "\n".join(errors[:10])
        QMessageBox.information(self, "取り込み結果", message)
        self.refresh()
        self.on_change()

    def delete_order(self):
        order_id = self.selected_id()
        if order_id is None:
            return
        if QMessageBox.question(self, "削除確認", "選択した生産計画の1工程と、その部品表・未進行手配を削除しますか？（同じ製番の他工程は維持します）") == QMessageBox.Yes:
            try: self.db.delete_order(order_id)
            except (ProcurementConflict, sqlite3.Error) as exc: QMessageBox.warning(self,"手配情報保護",str(exc)); return
            self.refresh()
            self.on_change()



class BomWidget(QWidget):
    HEADERS = ["製番", "組立工程ID", "品番", "品名", "数量", "図番", "材質", "手配工程数", "完了工程数", "備考"]

    def __init__(self, db: Database, on_change):
        super().__init__()
        self.db = db
        self.on_change = on_change
        root = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.production_filter = QComboBox()
        import_btn = QPushButton("CSV / Excel取り込み")
        paste_btn = QPushButton("Excel貼り付け")
        _mes_action_button(paste_btn, "primary")
        bulk_btn = QPushButton("一括アーカイブ／クリア")
        clear_btn = QPushButton("絞り込み解除")
        refresh_btn = QPushButton("更新")
        for button, kind in ((import_btn, "primary"), (bulk_btn, "danger"),
                             (clear_btn, "normal"), (refresh_btn, "normal")):
            _mes_action_button(button, kind)
        root.addWidget(_mes_action_heading("部品表の操作"))
        controls.addWidget(QLabel("製番")); controls.addWidget(self.production_filter)
        controls.addWidget(import_btn); controls.addWidget(paste_btn); controls.addWidget(bulk_btn); controls.addWidget(clear_btn)
        controls.addStretch(); controls.addWidget(refresh_btn)
        root.addLayout(controls)

        filter_box = QGroupBox("列ごとの検索・絞り込み（部分一致）")
        grid = QGridLayout(filter_box)
        self.column_filters = []
        for i, h in enumerate(self.HEADERS):
            e = QLineEdit(); e.setPlaceholderText(h); e.setClearButtonEnabled(True)
            e.textChanged.connect(self.apply_filters); self.column_filters.append(e)
            grid.addWidget(QLabel(h), (i//5)*2, i%5); grid.addWidget(e, (i//5)*2+1, i%5)
        root.addWidget(filter_box)

        self.table = QTableWidget(0, len(self.HEADERS))
        self.table.setHorizontalHeaderLabels(self.HEADERS)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSortingEnabled(True)
        root.addWidget(self.table)
        import_btn.clicked.connect(self.import_file); paste_btn.clicked.connect(lambda: self.import_file(paste=True)); bulk_btn.clicked.connect(lambda: open_data_management(self, self.db, self.on_change, "parts")); clear_btn.clicked.connect(self.clear_filters)
        refresh_btn.clicked.connect(self.refresh); self.production_filter.currentTextChanged.connect(self.refresh)

    def clear_filters(self):
        for e in self.column_filters: e.clear()
        self.production_filter.setCurrentText("すべて")

    def apply_filters(self):
        terms=[normalize_header(e.text()) for e in self.column_filters]
        for r in range(self.table.rowCount()):
            ok=all(not t or t in normalize_header(self.table.item(r,c).text() if self.table.item(r,c) else "") for c,t in enumerate(terms))
            self.table.setRowHidden(r, not ok)

    def refresh(self):
        values=sorted({r["production_no"] for r in self.db.list_orders()}); current=self.production_filter.currentText()
        self.production_filter.blockSignals(True); self.production_filter.clear(); self.production_filter.addItem("すべて"); self.production_filter.addItems(values)
        self.production_filter.setCurrentText(current if current in values else "すべて"); self.production_filter.blockSignals(False)
        selected=self.production_filter.currentText(); rows=self.db.list_parts(None if selected=="すべて" else selected)
        self.table.setSortingEnabled(False); self.table.setRowCount(len(rows))
        for i,r in enumerate(rows):
            vals=[r["production_no"],r["assembly_process"],r["part_no"],r["part_name"],int(r["quantity"]),r["drawing_no"],r["material"],r["procurement_count"],r["completed_count"] or 0,r["notes"]]
            for c,v in enumerate(vals):
                item=QTableWidgetItem(str(v));
                if c in (4,7,8): item.setTextAlignment(Qt.AlignRight|Qt.AlignVCenter)
                self.table.setItem(i,c,item)
        self.table.setSortingEnabled(True); self.apply_filters()

    def import_file(self, *, paste=False):
        labels={"production_no":"製番","assembly_process":"組立工程ID","part_no":"品番","part_name":"品名","quantity":"数量","drawing_no":"図番","material":"材質","notes":"備考","vendor":"発注先・作業区","due_date":"計画納期","issue_date":"出庫予定日","status":"状態"}
        try: data=read_entry_source(self,"部品表",labels,BOM_HEADER_ALIASES,("部品表",),paste=paste)
        except Exception as exc: QMessageBox.critical(self,"読込エラー",str(exc)); return
        if data is None: return
        dlg=TargetMappingDialog(data,labels,BOM_HEADER_ALIASES,{"production_no","assembly_process","part_no"},"BOM 列対応",self)
        if not dlg.exec(): return
        try: count,errors=self.db.upsert_bom_rows(dlg.mapped_rows(),data.source_file)
        except sqlite3.Error as exc: QMessageBox.critical(self,"取り込みエラー",str(exc)); return
        msg=f"{count}件を取り込みました。"+(f"\n\n未取込・警告: {len(errors)}件\n"+"\n".join(errors[:10]) if errors else "")
        QMessageBox.information(self,"取り込み結果",msg); self.refresh(); self.on_change()


def resolve_vendor_for_display(conn, value):
    from vendor_classification import resolve_vendor_name
    return resolve_vendor_name(conn,value) or value or ""


def setup_vendor_picker(dialog, db, form, label):
    combo = QComboBox()
    combo.setEditable(True)
    combo.setInsertPolicy(QComboBox.NoInsert)
    combo.addItem("")
    combo.addItems(db.vendor_display_values())
    row = QHBoxLayout()
    row.addWidget(combo, 1)
    register = QPushButton("マスタ登録・編集")
    row.addWidget(register)
    form.addRow(label, row)
    register.clicked.connect(lambda: register_vendor_for_picker(dialog, db, combo))
    return combo


def register_vendor_for_picker(parent, db, combo):
    from vendor_classification import resolve_vendor_name
    value = combo.currentText().strip()
    name = resolve_vendor_name(db.conn, value)
    existing = db.conn.execute("SELECT * FROM vendor_masters WHERE vendor_name=? COLLATE NOCASE", (name,)).fetchone() if name else None
    dlg = VendorDialog(existing, parent)
    if not existing:
        dlg.name.setText(value)
    else:
        # この入口では既存の識別名称を変えない。
        dlg.code.setReadOnly(True)
        dlg.name.setReadOnly(True)
    while dlg.exec():
        try:
            db.save_vendor(*dlg.data(), vendor_id=existing["id"] if existing else None, owner_kind=dlg.classification())
        except (sqlite3.Error, ValueError) as exc:
            QMessageBox.warning(parent, "マスタ登録エラー", str(exc))
            continue
        combo.clear()
        combo.addItem("")
        combo.addItems(db.vendor_display_values())
        combo.setCurrentText(dlg.data()[1])
        return True
    return False


def confirm_vendor_picker(parent, db, combo):
    from vendor_classification import resolve_vendor_name
    value = combo.currentText().strip()
    if not value:
        return True  # 計画段階の未確定を許容
    name = resolve_vendor_name(db.conn, value)
    if name:
        combo.setCurrentText(name)
        return True
    if QMessageBox.question(parent, "発注先・作業区未登録", f"「{value}」はマスタ未登録です。登録画面を開きますか？", QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes) != QMessageBox.Yes:
        return False
    return register_vendor_for_picker(parent, db, combo)


def confirm_processing_picker(parent, db, combo, kind, original_type, original_details):
    from processing_master import unregistered_processing_name, register_processing_name
    previous=(original_type,original_details) if original_type is not None else None
    name=unregistered_processing_name(db.conn,kind,combo.currentText(),previous=previous)
    if name is None:
        return True
    if QMessageBox.question(parent,"加工内容マスタ未登録",
            f"「{name}」は加工内容マスタに未登録です。マスタに登録しますか？",
            QMessageBox.Yes | QMessageBox.No,QMessageBox.No) != QMessageBox.Yes:
        return False
    try:
        with db.conn:
            register_processing_name(db.conn,name)
    except (ValueError,sqlite3.Error) as exc:
        QMessageBox.warning(parent,"加工内容マスタ登録エラー",str(exc))
        return False
    combo.clear(); combo.addItem(""); combo.addItems(db.master_values("processing_details")); combo.setCurrentText(name)
    return True


class ProcurementDialog(QDialog):
    def __init__(self, db: Database, row=None, parent=None, *, part_id=None, tree_edit=False):
        super().__init__(parent); self.db=db; self.tree_edit=tree_edit; self.setWindowTitle("手配工程")
        form=QFormLayout(self)
        self.fixed_part_id = row["part_id"] if row is not None else part_id
        if self.fixed_part_id is None:
            raise ValueError("対象部品を指定してください。")
        self.part=QComboBox(); self.part_rows=db.part_choices()
        for p in self.part_rows:
            if p["id"] != self.fixed_part_id: continue
            self.part.addItem(f'{p["production_no"]} / {p["assembly_process"]} / {p["part_no"]} {p["part_name"]}', p["id"])
        self.order=QSpinBox(); self.order.setRange(0,9990); self.order.setSingleStep(10); self.order.setValue(10)
        self.original_row = dict(row) if row is not None else None
        self.confirm_definition_correction = False
        self.admin_rollback = None
        self.original_type = row["procurement_type"] if row is not None else None
        self.original_details = row["processing_details"] if row is not None else None
        self.kind=QComboBox()
        for label, value in edit_choices(self.original_type, db.master_values("procurement_type")):
            self.kind.addItem(label, value)
        self.kind.setCurrentIndex(max(0, self.kind.findData(self.original_type or "")))
        self.details=QComboBox(); self.details.addItem(""); self.details.addItems(db.master_values("processing_details")); self.details.setEditable(True); self.details.setInsertPolicy(QComboBox.NoInsert)
        self.vendor=None
        self.due=DateField(); self.issue=DateField(); self.received=DateField(); self.planned_start=DateField()
        self.planned_start.set_iso(None)
        self.due.set_iso(None)
        self.requested_due=DateField(); self.requested_due.set_iso(None)
        self.response_due=DateField(); self.response_due.set_iso(None)
        self.received.set_iso(None)
        self.status=QComboBox(); self.status.addItems(db.master_values("status") or STATUSES); self.status.setEditable(True); self.notes=QTextEdit(); self.notes.setMaximumHeight(80)
        form.addRow("対象部品",self.part); form.addRow("工程順",self.order); form.addRow("手配区分",self.kind)
        form.addRow("加工内容",self.details); self.vendor=setup_vendor_picker(self,db,form,"発注先・作業区"); form.addRow("着手予定日",self.planned_start); form.addRow("計画納期（従来の納期）",self.due)
        form.addRow("指示納期",self.requested_due)
        copy_due=QPushButton("計画納期を指示納期へコピー"); copy_due.clicked.connect(lambda: self.requested_due.set_iso(self.due.iso()))
        form.addRow("",copy_due)
        form.addRow("回答納期",self.response_due)
        form.addRow("出庫予定日",self.issue); form.addRow("実績入荷日",self.received); form.addRow("ステータス",self.status); form.addRow("備考",self.notes)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel); buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); form.addRow(buttons)
        if self.part.count() == 0:
            if row is None:
                raise ValueError("選択した対象部品が見つかりません。")
            self.part.addItem(f'対象部品 ID={self.fixed_part_id}（一覧に存在しません）', self.fixed_part_id)
        self.part.setCurrentIndex(0)
        self.part.setEnabled(False)
        self.part.setToolTip("対象部品を変更するには、一覧から選び直してください。")
        if row:
            if row["is_additional"]:
                self.setWindowTitle("追加手配工程の編集")
                extra_info = QLabel(additional_detail(row)); extra_info.setWordWrap(True)
                extra_info.setTextInteractionFlags(Qt.TextSelectableByMouse)
                form.insertRow(1, "追加手配情報", extra_info)
            self.order.setValue(row["process_order"])
            self.details.setCurrentText(row["processing_details"]); self.vendor.setCurrentText(resolve_vendor_for_display(db.conn,row["vendor"]))
            self._set_date(self.planned_start,row["planned_start_date"]); self._set_date(self.due,row["due_date"]); self._set_date(self.issue,row["issue_date"]); self._set_date(self.received,row["actual_received_date"])
            self.requested_due.set_iso(row["requested_due_date"]); self.response_due.set_iso(row["response_due_date"])
            self.status.setCurrentText(row["status"]); self.notes.setPlainText(row["notes"])
            if not self.tree_edit and row["id"] in completed_procurement_ids(db.conn):
                completion_note = QLabel("製作指示の工程は完了（進捗100%）です。下のステータスは従来の手配・入荷記録です。工程完了の訂正は製作指示から行ってください。")
                completion_note.setWordWrap(True)
                form.insertRow(form.rowCount()-1, completion_note)
        self._status_kind = self.kind.currentData()
        self.kind.currentIndexChanged.connect(self._update_status_labels)
        self._update_status_labels()
        if self.tree_edit:
            self.setWindowTitle("手配工程の計画情報（状態・入荷実績は参照のみ）")
            self.status.setEditable(False)
            self.status.setEnabled(False)
            self.received.setEnabled(False)
            hint=QLabel("状態・実績入荷日は参照専用です。手配確定・実績入荷日の訂正は手配タブ、製作指示連携済みの加工・納品・物流実績の更新や巻き戻しは製作指示で行ってください。")
            hint.setWordWrap(True)
            form.insertRow(form.rowCount()-1,hint)
        self.details.setEnabled(process_editable(self.kind.currentData()))
        mode = getattr(db, "admin_mode", None)
        if row is not None and mode is not None and mode.enabled and not self.tree_edit:
            rollback_btn = QPushButton("管理者：ステータスを巻き戻す…")
            rollback_btn.clicked.connect(self.choose_admin_rollback)
            form.insertRow(form.rowCount()-1, rollback_btn)
    def _update_status_labels(self, *_):
        if self.tree_edit:
            row = self.original_row
            # Same projection as the tree; do not reinterpret raw legacy labels when saving.
            label = projected_status(row["procurement_type"], row["status"],
                                     row["id"] in completed_procurement_ids(self.db.conn)) if row else ""
            self.status.clear(); self.status.addItem(label or "未確認")
            self.status.setEnabled(False)
            return
        raw = stored_status(self._status_kind, self.status.currentText())
        self._status_kind = self.kind.currentData()
        values = list(self.db.master_values("status") or STATUSES)
        if self.original_row is not None and is_final_link(self.db.conn,self.original_row["id"]):
            values = values + list(LOGISTICS_STAGES)
        else:
            values = [v for v in values if v not in ("検査済","出庫準備")]
        labels = [display_status(self._status_kind, v) for v in values]
        self.status.clear(); self.status.addItems(list(dict.fromkeys(labels)))
        self.status.setCurrentText(display_status(self._status_kind, raw))

    def choose_admin_rollback(self):
        if self.tree_edit:
            return
        from admin_procurement import STATES
        old = self.original_row["status"]
        if canonical_stage(old) in LOGISTICS_STAGES and is_final_link(self.db.conn,self.original_row["id"]):
            STATES=("発注済",)+LOGISTICS_STAGES
        current = canonical_stage(old)
        choices = list(STATES[:STATES.index(current)]) if current in STATES else []
        if not choices:
            QMessageBox.information(self, "巻き戻し", "前の標準ステータスがありません。"); return
        target, ok = QInputDialog.getItem(self, "管理者：巻き戻し", "訂正後のステータス", [display_status(self.original_type, x) for x in choices], len(choices)-1, False)
        if not ok: return
        target = stored_status(self.original_type, target)
        if QMessageBox.warning(self, "管理者：巻き戻し確認",
                f"{display_status(self.original_type, old)} → {display_status(self.original_type, target)} に変更します。\n関連する製作指示の工程状態も訂正される場合があります。\n手配日付・数量実績・手配内容は変更しません。\nこの画面で編集中の他項目は保存しません。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes: return
        self.admin_rollback = (self.original_row, target)
        super().accept()
    def accept(self):
        old = self.original_row
        from admin_procurement import STATES as rollback_states
        if old is not None and not self.tree_edit:
            previous, target = old["status"], stored_status(self.kind.currentData(), self.status.currentText())
            if previous in rollback_states and target in rollback_states and rollback_states.index(target) < rollback_states.index(previous):
                mode = getattr(self.db, "admin_mode", None)
                message = "ステータスの巻き戻しには管理者モードが必要です。" if not getattr(mode, "enabled", False) else "管理者：ステータスを巻き戻す… ボタンから訂正してください。"
                QMessageBox.warning(self, "巻き戻し", message); return
        if not confirm_vendor_picker(self, self.db, self.vendor):
            return
        self.confirm_definition_correction = False
        old = self.original_row
        if old is not None and protection_reasons(old):
            data = self.data()
            if any(data[k] != old.get(k) for k in ("procurement_type", "processing_details", "vendor")):
                if QMessageBox.question(self, "進行済み工程の登録内容訂正",
                    "手配区分・加工内容・担当先の登録内容を訂正しますか？\n"
                    "発注状態・進行記録は保持します。実際の発注先変更・取消を行う機能ではありません。\n"
                    "製作指示接続済み・納入済み等の工程は対象外です。",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                    return
                self.confirm_definition_correction = True
        if not confirm_processing_picker(self,self.db,self.details,self.kind.currentData(),self.original_type,self.original_details):
            return
        super().accept()
    def _set_date(self, field, value):
        field.set_iso(value)
    def data(self):
        if self.admin_rollback is not None:
            return {"_admin_rollback": self.admin_rollback}
        kind, details = edited_definition(self.kind.currentData(), self.details.currentText(),
                                          self.original_type, self.original_details)
        return {"_confirm_definition_correction":self.confirm_definition_correction,"part_id":self.fixed_part_id,"process_order":self.order.value(),"procurement_type":kind,"processing_details":details,"vendor":self.vendor.currentText().strip(),"planned_start_date":self.planned_start.iso(),"due_date":self.due.iso(),"requested_due_date":self.requested_due.iso(),"response_due_date":self.response_due.iso(),"issue_date":self.issue.iso(),"actual_received_date":self.original_row["actual_received_date"] if self.tree_edit else self.received.iso(),"status":self.original_row["status"] if self.tree_edit else stored_status(kind, self.status.currentText()),"notes":self.notes.toPlainText().strip()}


class ProcurementsWidget(QWidget):
    """部品を選び、その部品の持ち回り手配工程を工程順で確認する画面。"""

    supply_requested = Signal(int)  # positive part ID / negative bulk order ID
    work_order_issued = Signal(int)

    PROCESS_HEADERS = ["進捗率", "工程順", "手配区分", "加工内容", "発注先・作業区", "計画納期", "出庫予定日", "実績入荷日", "状態", "判定", "着手予定日", "指示納期", "回答納期", "回答差(日)"]

    def __init__(self, db, on_change):
        super().__init__()
        self.db = db
        self.on_change = on_change
        self.current_part_id = None
        self.current_bulk_id = None
        root = QVBoxLayout(self)

        toolbar = QHBoxLayout()
        self.prod = QComboBox(); self.prod.addItem("すべて")
        self.search = QLineEdit(); self.search.setPlaceholderText("製番・組立工程・品番・品名を検索")
        self.status_filter = QComboBox(); self.status_filter.addItem("すべて"); self.status_filter.addItems(list(dict.fromkeys(STATUSES + ["手配済", "完了", *map(logistics_label, LOGISTICS_STAGES)])))
        self.problem_only = QCheckBox("要対応工程のみ")
        clear_filter_btn = _mes_action_button(QPushButton("絞り込みを解除"))
        clear_filter_btn.setToolTip("製番・部品検索・状態・要対応工程のみの絞り込みを解除します。")
        refresh = _mes_action_button(QPushButton("更新"))
        toolbar.addWidget(QLabel("製番")); toolbar.addWidget(self.prod)
        toolbar.addWidget(QLabel("部品検索")); toolbar.addWidget(self.search, 1)
        toolbar.addWidget(QLabel("状態")); toolbar.addWidget(self.status_filter)
        toolbar.addWidget(self.problem_only)
        toolbar.addWidget(clear_filter_btn); toolbar.addWidget(refresh)
        root.addLayout(toolbar)

        def action_button(label, callback, kind="normal", tooltip=None):
            button = _mes_action_button(QPushButton(label), kind)
            button.clicked.connect(callback)
            if tooltip: button.setToolTip(tooltip)
            return button

        def action_group(title, buttons, columns=2):
            group = QGroupBox(title)
            grid = QGridLayout(group)
            for i, button in enumerate(buttons):
                grid.addWidget(button, i//columns, i%columns)
            return group

        new_parts_btn = action_button("新規部品手配", self.add_part_requirements, "primary")
        extra_btn = action_button("既存部品の追加手配", self.add_additional_item)
        apply_master = action_button("加工工程マスタで展開", self.apply_part_master, "primary")
        schedule_btn = action_button("部品日程の試算", self.choose_schedule_scope, "primary")
        requirements_btn = action_button("部品所要量検索", self.show_requirements, tooltip="製番横断・部品所要量検索")
        candidate_btn = action_button("まとめ手配候補", self.open_candidates)
        registered_btn = action_button("まとめ手配登録一覧", self.open_registered_orders)
        issue_btn = action_button("製作指示を発行", self.issue_work_order, "primary")
        batch_issue_btn = action_button("製作指示を一括発行", self.issue_work_orders_batch, "primary")
        groups = QHBoxLayout()
        groups.addWidget(action_group("部品・工程準備", (new_parts_btn, extra_btn, apply_master)))
        groups.addWidget(action_group("手配計画", (schedule_btn, requirements_btn, candidate_btn, registered_btn)))
        groups.addWidget(action_group("製作指示", (issue_btn, batch_issue_btn), 1))

        data_btn = _mes_action_button(QPushButton("入出力・一括管理"))
        data_menu = QMenu(data_btn)
        data_menu.addAction("部品CSV / Excel取り込み", self.import_part_requirements)
        data_menu.addAction("部品Excel貼り付け", lambda: self.import_part_requirements(paste=True))
        data_menu.addAction("手配工程CSV / Excel取り込み", self.import_file)
        data_menu.addAction("手配工程Excel貼り付け", lambda: self.import_file(paste=True))
        data_menu.addAction("部品CSVテンプレート出力", self.export_part_template)
        data_menu.addSeparator()
        data_menu.addAction("一括アーカイブ／クリア", lambda: open_data_management(self, self.db, self.on_change, "procurements"))
        data_btn.setMenu(data_menu)
        groups.addWidget(action_group("データ管理", (data_btn,), 1))
        groups.addStretch(1)
        root.addLayout(groups)

        add = action_button("手配工程を追加", self.add_item, "primary")
        edit = action_button("選択工程を編集", self.edit_item)
        delete = action_button("選択工程を削除", self.delete_item, "danger")
        note = QLabel("左は供給対象一覧です。まとめ手配済みの通常分はまとめ製番で表示し、追加手配は要求元にも表示します。右は対象の手配工程またはまとめ手配の登録時工程（参考）です。")
        note.setWordWrap(True)
        root.addWidget(note)

        splitter = QSplitter(Qt.Horizontal)
        left = QWidget(); left_layout = QVBoxLayout(left); left_layout.setContentsMargins(0,0,0,0)
        left_title = QLabel("手配対象一覧（ダブルクリックで進捗ツリーへ）")
        left_title.setStyleSheet("font-size:16px; font-weight:bold; padding:4px;")
        left_layout.addWidget(left_title)
        self.parts = HistoryTooltipTable(0, 7, history_column=6)
        self.parts.setHorizontalHeaderLabels(["製番", "組立工程ID", "品番", "品名", "手配個数", "手配進捗／状態", "計画解除履歴"])
        self.parts.setSelectionBehavior(QTableWidget.SelectRows)
        self.parts.setSelectionMode(QTableWidget.SingleSelection)
        self.parts.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.parts.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        for c, width in enumerate((165, 110, 140, 160, 90, 190, 115)):
            self.parts.setColumnWidth(c, width)
        self.parts.horizontalHeader().sectionDoubleClicked.connect(self.parts.resizeColumnToContents)
        self.parts.horizontalHeader().setStretchLastSection(True)
        self.parts.setAlternatingRowColors(True)
        left_layout.addWidget(self.parts)

        right = QWidget(); right_layout = QVBoxLayout(right); right_layout.setContentsMargins(0,0,0,0)
        self.part_title = QLabel("部品を選択してください")
        self.part_title.setStyleSheet("font-size:18px; font-weight:bold; padding:6px;")
        self.part_meta = QLabel("")
        self.part_meta.setStyleSheet("padding: 0 6px 6px 6px;")
        self.part_meta.setWordWrap(True)
        self.part_quantity = QLabel("")
        self.part_quantity.setStyleSheet("font-size: 18px; font-weight: bold; padding: 0 6px 4px 6px;")
        self.part_quantity.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.part_progress = QProgressBar(); self.part_progress.setRange(0,100); self.part_progress.setFormat("部品進捗 %p%")
        self.part_progress.setMaximumHeight(24)
        right_layout.addWidget(self.part_title)
        right_layout.addWidget(self.part_quantity)
        right_layout.addWidget(self.part_meta)
        right_layout.addWidget(self.part_progress)
        selected_actions = QHBoxLayout()
        for button in (add, edit, delete): selected_actions.addWidget(button)
        selected_actions.addStretch(1)
        right_layout.addLayout(selected_actions)
        self.processes = HistoryTooltipTable(0, len(self.PROCESS_HEADERS), history_column=None)
        self.processes.setHorizontalHeaderLabels(self.PROCESS_HEADERS)
        self.processes.horizontalHeaderItem(0).setToolTip("工程単位の進捗率です。工程完了は100％。手配全体の進捗率は上の手配進捗バーを確認してください。")
        self.processes.setSelectionBehavior(QTableWidget.SelectRows)
        self.processes.setSelectionMode(QTableWidget.SingleSelection)
        self.processes.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.processes.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.processes.horizontalHeader().setStretchLastSection(False)
        self.processes.horizontalHeader().setSectionResizeMode(9, QHeaderView.Stretch)
        self.processes.setAlternatingRowColors(True)
        right_layout.addWidget(self.processes)

        self.detail = QGroupBox("選択工程の詳細")
        dg = QGridLayout(self.detail)
        self.detail_labels = {}
        for idx, key in enumerate(["工程順", "手配区分", "加工内容", "発注先・作業区", "計画納期", "状態", "判定", "備考", "指示納期", "回答納期", "回答差(日)", *QUANTITY_LABELS, *DELIVERY_LABELS]):
            value = QLabel("-"); value.setWordWrap(True); value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.detail_labels[key] = value
            dg.addWidget(QLabel(key), idx//4, (idx%4)*2)
            dg.addWidget(value, idx//4, (idx%4)*2+1)
        right_layout.addWidget(self.detail)

        splitter.addWidget(left); splitter.addWidget(right); splitter.setStretchFactor(0, 2); splitter.setStretchFactor(1, 5)
        root.addWidget(splitter, 1)

        self.individual_buttons = (add, edit, delete, apply_master, schedule_btn)
        self.parts.itemSelectionChanged.connect(self.select_part)
        self.parts.cellDoubleClicked.connect(self.open_supply_in_tree)
        self.processes.itemSelectionChanged.connect(self.show_process_detail)
        self.processes.currentCellChanged.connect(self.show_process_detail)
        self.processes.doubleClicked.connect(self.edit_item)
        self.prod.currentTextChanged.connect(self.refresh)
        self.search.textChanged.connect(self.apply_part_filter)
        self.status_filter.currentTextChanged.connect(self.load_processes)
        self.problem_only.toggled.connect(self.load_processes)
        clear_filter_btn.clicked.connect(self.clear_filters)
        refresh.clicked.connect(self.refresh)

    def clear_filters(self):
        """一覧と工程の絞り込みを解除し、選択を可能な限り維持する。"""
        controls = (self.prod, self.search, self.status_filter, self.problem_only)
        previous = [control.blockSignals(True) for control in controls]
        try:
            self.prod.setCurrentIndex(0)
            self.search.clear()
            self.status_filter.setCurrentIndex(0)
            self.problem_only.setChecked(False)
        finally:
            for control, blocked in zip(controls, previous):
                control.blockSignals(blocked)
        self.refresh()

    @staticmethod
    def progress_for_status(status):
        return ProgressTreeWidget.STATUS_PROGRESS.get(status or "未手配", 0)

    @staticmethod
    def judgement(row, completed=False):
        from progress_procurement_snapshot import planning_judgement
        return planning_judgement(row, completed, date.today())

    def open_registered_orders(self):
        show_registered_orders(self, self.db.conn)
        self.on_change()

    def open_candidates(self):
        before = {r[0] for r in list_bulk_orders(self.db.conn)}
        show_candidates(self, self.db.conn)
        created = [r for r in list_bulk_orders(self.db.conn) if r[0] not in before]
        if created:
            # Show the new supply immediately, even if a source order was filtered.
            self.prod.blockSignals(True)
            self.prod.setCurrentText("すべて")
            self.prod.blockSignals(False)
            self.search.blockSignals(True); self.search.clear(); self.search.blockSignals(False)
            self.current_bulk_id = created[0][0]
            self.current_part_id = None
        self.on_change()

    def refresh(self):
        parts = supply_list_rows(self.db.conn, self.db.list_parts())
        values = sorted({r["production_no"] for r in parts})
        current = self.prod.currentText()
        self.prod.blockSignals(True); self.prod.clear(); self.prod.addItem("すべて"); self.prod.addItems(values)
        self.prod.setCurrentText(current if current in values else "すべて"); self.prod.blockSignals(False)
        selected_prod = self.prod.currentText()
        if selected_prod != "すべて": parts = [r for r in parts if r["production_no"] == selected_prod]
        all_proc = self.db.list_procurements()
        self._completed_ids = completed_procurement_ids(self.db.conn)
        started_ids = started_procurement_ids(self.db.conn)
        proc_by_part = {}
        for r in all_proc: proc_by_part.setdefault(r["part_id"], []).append(r)
        previous = -self.current_bulk_id if self.current_bulk_id else self.current_part_id
        previous_block = self.parts.blockSignals(True)
        self.parts.clearSelection()
        self.parts.setRowCount(len(parts))
        select_row = -1
        releases = released_requirement_history(self.db.conn, [(r["id"],r["production_no"],r["assembly_process"],r["part_no"]) for r in parts if r["id"] > 0])
        for i, r in enumerate(parts):
            procs = proc_by_part.get(r["id"], [])
            if r.get("bulk_covered"): procs = [x for x in procs if x["is_additional"]]
            progress_text = route_progress_text(procs, self._completed_ids, ProgressTreeWidget.STATUS_PROGRESS, started_ids, covered=bool(r.get("bulk_covered")))
            vals = [r["production_no"], r["assembly_process"], r["part_no"], r["part_name"], int(r["quantity"] or 0), "計画登録" if r["id"] < 0 else progress_text]
            if r["id"] > 0 and (r.get("additional_quantity") != 0):
                extra = r.get("additional_quantity")
                vals[4] = ("要確認" if extra is None else f"追加 {extra:,}") if r.get("bulk_covered") else ("要確認" if extra is None else f'{int(r["quantity"] or 0):,} + 追加 {extra:,}')
            if r["id"] < 0 and r.get("additional_quantity",0):
                vals[4] = f'{r["quantity"]:,} + 追加 {r["additional_quantity"]:,}'
            records = releases.get((r["id"],r["production_no"],r["assembly_process"],r["part_no"]), [])
            vals.append(f"{len(records)}件（参考）" if records else "—")
            for c, v in enumerate(vals):
                item = QTableWidgetItem(str(v))
                if c == 6: item.setToolTip(release_history_text(records))
                if c == 0: item.setData(Qt.UserRole, r["id"])
                if c in (4,5): item.setTextAlignment(Qt.AlignRight|Qt.AlignVCenter)
                self.parts.setItem(i,c,item)
            if r["id"] == previous: select_row = i
        self.apply_part_filter()
        if select_row >= 0 and not self.parts.isRowHidden(select_row): self.parts.selectRow(select_row)
        else:
            first = next((i for i in range(self.parts.rowCount()) if not self.parts.isRowHidden(i)), None)
            if first is not None: self.parts.selectRow(first)
        self.parts.blockSignals(previous_block)
        self.select_part()

    def apply_part_filter(self):
        term = normalize_header(self.search.text())
        for r in range(self.parts.rowCount()):
            text = " ".join(self.parts.item(r,c).text() for c in (0,1,2,3) if self.parts.item(r,c))
            self.parts.setRowHidden(r, bool(term) and term not in normalize_header(text))

    def open_supply_in_tree(self, row, _column):
        item = self.parts.item(row, 0)
        if item is not None and not self.parts.isRowHidden(row):
            key = item.data(Qt.UserRole)
            if key is not None and key != 0:
                self.supply_requested.emit(int(key))

    def select_part(self):
        key = self._selected_row_id(self.parts)
        self.current_bulk_id = -key if key is not None and key < 0 else None
        self.current_part_id = key if key is not None and key > 0 else None
        for button in self.individual_buttons:
            button.setEnabled(self.current_bulk_id is None)
        self.load_processes()

    def load_bulk_processes(self):
        order = next((r for r in list_bulk_orders(self.db.conn) if r[0] == self.current_bulk_id), None)
        self.processes.blockSignals(True)
        self.processes.clearSelection()
        self.processes.setRowCount(0)
        self.part_progress.setValue(0)
        self.part_quantity.clear()
        self.part_progress.setFormat("工程別進捗：未管理")
        for label in self.detail_labels.values(): label.setText("-")
        if order:
            demands, route = order_details(self.db.conn, order[0])
            self.part_title.setText(f'{order[1]} / {order[2]}')
            additions = list_bulk_additions(self.db.conn, order[0])
            extra = sum(a['quantity'] for a in additions)
            self.part_quantity.setText(f"まとめ手配個数：{order[3]:,} 個" + (f" / 追加：{extra:,} 個 / 合計：{order[3]+extra:,} 個" if extra else ""))
            self.part_meta.setText(f'計画着手 {order[4]} / 納品期限 {order[5]} / 必要 {order[6]}稼働日\n登録時の工程（参考・工程別日程未設定） / 要求元：' + '、'.join(f'{d[0]} {d[2]}個' for d in demands))
            steps = route[2] if self.status_filter.currentText() in ("すべて", "未手配") else []
            extra_steps = [(a,step) for a in additions for step in a['steps']] if self.status_filter.currentText() in ("すべて", "未手配") else []
            self.processes.setRowCount(len(steps)+len(extra_steps))
            for i, step in enumerate(steps):
                vals = ["",step[0],step[1],step[2],step[3],"","","","計画登録","参考工程", "", "", "", ""]
                for c, v in enumerate(vals): self.processes.setItem(i,c,QTableWidgetItem(str(v or "")))
            for i,(addition,step) in enumerate(extra_steps,len(steps)):
                vals = ["",step[0],f"追加 / {addition['quantity']}個 / {step[1]}",step[2],step[3],"","","","計画登録","参考工程", "", "", "", ""]
                for c,v in enumerate(vals):
                    item=QTableWidgetItem(str(v or "")); item.setToolTip(bulk_addition_detail(addition)); self.processes.setItem(i,c,item)
        else:
            self.part_title.setText("まとめ手配が見つかりません"); self.part_meta.setText("")
        self.processes.blockSignals(False)


    def load_processes(self):
        if self.current_bulk_id is not None:
            self.load_bulk_processes(); return
        self.part_progress.setFormat("部品進捗 %p%")
        self.part_quantity.clear()
        rows = self.db.list_procurements(self.current_part_id) if self.current_part_id else []
        covered = self.current_part_id in bulk_progress_view(self.db.conn)[1]
        if covered: rows = [r for r in rows if r["is_additional"]]
        if rows:
            r0=rows[0]
            self.part_title.setText(f'{r0["part_no"]}  {r0["part_name"]}')
            extra = additional_quantities(self.db.conn).get(self.current_part_id, 0)
            base = "通常分：まとめ手配" if covered else f'必要数量：{int(r0["quantity"] or 0):,} 個'
            self.part_quantity.setText(base + (" / 追加数量：要確認" if extra is None else f" / 追加数量：{extra:,} 個" if extra else ""))
            self.part_meta.setText(f'製番 {r0["production_no"]} / 組立工程 {r0["assembly_process"]}')
        elif self.current_part_id:
            part = next((r for r in self.db.list_parts() if r["id"]==self.current_part_id), None)
            if part:
                self.part_title.setText(f'{part["part_no"]}  {part["part_name"]}')
                self.part_quantity.setText(f'手配個数：{int(part["quantity"] or 0):,} 個')
                self.part_meta.setText(f'製番 {part["production_no"]} / 組立工程 {part["assembly_process"]} / 手配工程なし')
        else:
            self.part_title.setText("部品を選択してください"); self.part_meta.setText("")
        status_filter=self.status_filter.currentText(); problem_only=self.problem_only.isChecked()
        self._completed_ids = completed_procurement_ids(self.db.conn)
        display=[]
        from progress_procurement_snapshot import display_judgement, requires_attention
        today = date.today()
        actual_attention = attention_index(self.db.conn, (r["id"] for r in rows), today)
        for r in rows:
            judge=display_judgement(r, r["id"] in self._completed_ids, actual_attention.get(r["id"]), today)
            if status_filter!="すべて" and projected_status(r["procurement_type"], r["status"], r["id"] in self._completed_ids)!=status_filter: continue
            if problem_only and not requires_attention(r, judge): continue
            display.append((r,judge))
        previous_id = self.selected_id()
        previous_block = self.processes.blockSignals(True)
        self.processes.clearSelection()
        self.processes.setRowCount(len(display))
        select_row = 0
        progress_values=[]
        for i,(r,judge) in enumerate(display):
            if r["id"] == previous_id: select_row = i
            progress=projected_progress(self.progress_for_status(r["status"]), r["id"] in self._completed_ids); progress_values.append(progress)
            icon="✔" if progress==100 else "▶" if r["status"] not in ("未手配","") else "□"
            vals=[f"{icon} {progress}%",r["process_order"],(additional_label(r)+" / " if r["is_additional"] else "")+r["procurement_type"],display_processing_content(r["procurement_type"],r["processing_details"]),r["vendor"],r["due_date"] or "",r["issue_date"] or "",r["actual_received_date"] or "",projected_status(r["procurement_type"],r["status"],r["id"] in self._completed_ids),judge,r["planned_start_date"] or "",r["requested_due_date"] or "",r["response_due_date"] or "",response_delay(r["requested_due_date"],r["response_due_date"])]
            for c,v in enumerate(vals):
                item=QTableWidgetItem(str(v))
                if r["is_additional"]: item.setToolTip(additional_detail(r))
                if c==0: item.setData(Qt.UserRole,r["id"])
                if c in (0,1): item.setTextAlignment(Qt.AlignCenter)
                if c==8 and r["status"]=="出庫済":
                    from assembly_completion import deemed_procurement_history
                    history=deemed_procurement_history(self.db.conn,r["id"])
                    if history: item.setToolTip((item.toolTip()+"\n" if item.toolTip() else "")+history)
                if c==8: item.setForeground(_mes_status_qcolor({"未手配":"red","発注済":"darkorange","手配済":"darkorange","完了":"green","納入済":"blue","検査済":"purple","入庫済":"purple","入庫済（確認）":"purple","出庫準備":"darkorange","出庫済":"green"}.get(str(v),"black")))
                if c==9: item.setForeground(_mes_status_qcolor("green" if judge in ("正常","完了") else "red" if is_late(judge) or "工程停止" in judge else "darkorange"))
                self.processes.setItem(i,c,item)
        self._route_progress_rows = rows
        self._route_progress_covered = covered
        self._route_progress_started = started_procurement_ids(self.db.conn)
        self.part_meta.setText(self.part_meta.text() + "\n手配進捗：" + route_progress_text(rows, self._completed_ids, ProgressTreeWidget.STATUS_PROGRESS, self._route_progress_started, covered=covered))
        if self.processes.rowCount(): self.processes.selectRow(select_row)
        self.processes.blockSignals(previous_block)
        self.show_process_detail()

    @staticmethod
    def _selected_row_id(table):
        rows = table.selectionModel().selectedRows(0)
        if not rows:
            return None
        item = table.item(rows[0].row(), 0)
        return item.data(Qt.UserRole) if item is not None else None

    def selected_id(self):
        return self._selected_row_id(self.processes)

    def show_process_detail(self, *_):
        if self.current_bulk_id is not None: return
        pid=self.selected_id(); row=self.db.get_procurement(pid) if pid else None
        label, summary = selected_route_progress(
            getattr(self, '_route_progress_rows', []), getattr(self, '_completed_ids', set()),
            ProgressTreeWidget.STATUS_PROGRESS, getattr(self, '_route_progress_started', set()),
            selected_id=pid, covered=getattr(self, '_route_progress_covered', False))
        self.part_progress.setFormat(f"{label} 手配進捗 %p% / {summary.status}" if summary.percent is not None else f"{label} 手配進捗：未確定 / {summary.status}")
        self.part_progress.setValue(summary.percent if summary.percent is not None else 0)
        if not row:
            for lbl in self.detail_labels.values(): lbl.setText("-")
            return
        full=next((r for r in self.db.list_procurements(row["part_id"]) if r["id"]==pid),None)
        judge=self.judgement(full, pid in self._completed_ids) if full else "-"
        if full:
            judge=attention_judgement(operation_attention(self.db.conn, pid, date.today()), (judge, "green", judge not in ("完了", "正常")), pid in self._completed_ids)[0]
        values={"工程順":str(row["process_order"]),"手配区分":row["procurement_type"] or "-","加工内容":display_processing_content(row["procurement_type"],row["processing_details"]) or "-","発注先・作業区":row["vendor"] or "-","計画納期":row["due_date"] or "-","状態":projected_status(row["procurement_type"],row["status"],pid in self._completed_ids) or "-","判定":judge,"備考":row["notes"] or "-", "指示納期":row["requested_due_date"] or "-", "回答納期":row["response_due_date"] or "-", "回答差(日)":response_delay(row["requested_due_date"],row["response_due_date"]) or "-"}
        values.update(quantity_labels(self.db.conn, pid))
        values.update(delivery_labels(self.db.conn, pid))
        for k,v in values.items(): self.detail_labels[k].setText(v)

    def import_file(self, *, paste=False):
        labels={"supply_kind":"手配種別","production_no":"製番","assembly_process":"組立工程ID","part_no":"品番","process_order":"工程順","procurement_type":"手配区分","processing_details":"加工内容","vendor":"発注先・作業区","planned_start_date":"着手予定日","due_date":"計画納期","requested_due_date":"指示納期","response_due_date":"回答納期","issue_date":"出庫予定日","actual_received_date":"実績入荷日","status":"登録状態","notes":"備考"}
        try:
            data=read_entry_source(self,"手配工程",labels,PROCUREMENT_HEADER_ALIASES,("手配",),paste=paste)
            if data is None: return
            from progress_procurement_snapshot import procurement_import_frame
            data.frame=procurement_import_frame(data.frame)
        except Exception as exc: QMessageBox.critical(self,"読込エラー",str(exc)); return
        required={"production_no","assembly_process","part_no","process_order"}
        if any(normalize_header(c)==normalize_header("手配種別") for c in data.frame.columns): required.add("supply_kind")
        dlg=ImportDialog(data,labels,PROCUREMENT_HEADER_ALIASES,required,"手配工程 列対応",self)
        if not dlg.exec(): return
        added,updated,errors=self.db.upsert_procurement_rows(dlg.mapped_rows(),data.source_file)
        msg=f"追加 {added}件、更新 {updated}件を取り込みました。"
        if errors: msg+=f"\n\n未取込・警告: {len(errors)}件\n"+"\n".join(errors[:12])
        QMessageBox.information(self,"取り込み結果",msg); self.on_change()

    def export_part_template(self):
        orders = list(self.db.list_orders())
        selected = None
        if self.current_part_id is not None:
            row = self.db.conn.execute("SELECT production_order_id FROM parts WHERE id=?", (self.current_part_id,)).fetchone()
            if row: selected = row[0]
        dlg = QDialog(self); dlg.setWindowTitle("部品CSVテンプレート出力")
        layout = QVBoxLayout(dlg)
        layout.addWidget(QLabel("組立工程IDは生産計画の「組立工程ID」列と同じ値です。品番・数量などを記入して取り込んでください。"))
        target = QComboBox()
        target.addItem("空テンプレート（列名のみ）", None)
        target.addItem("登録先一覧（全製番・全組立工程）", "all")
        for order in orders:
            target.addItem(f'{order["production_no"]} / {order["assembly_process"]}', order["id"])
        if selected is not None:
            idx = target.findData(selected)
            if idx >= 0: target.setCurrentIndex(idx)
        layout.addWidget(target)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept); buttons.rejected.connect(dlg.reject); layout.addWidget(buttons)
        if not dlg.exec(): return
        choice = target.currentData()
        path, _ = QFileDialog.getSaveFileName(self, "部品CSVテンプレートを保存", str(APP_DIR / "parts_template.csv"), "CSV (*.csv)")
        if not path: return
        if not path.lower().endswith(".csv"): path += ".csv"
        try:
            write_part_template(self.db.conn, path, choice)
        except (OSError, PartEntryError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "出力エラー", str(exc)); return
        QMessageBox.information(self, "出力完了", path)

    def import_part_requirements(self, *, paste=False):
        labels = dict(zip(("production_no", "assembly_process", *PART_ENTRY_FIELDS),
                          ("製番", "組立工程ID", "品番", "品名", "数量", "図番", "材質", "備考")))
        aliases = {k: BOM_HEADER_ALIASES[k] for k in labels}
        aliases["quantity"] = [*aliases["quantity"], "手配個数", "必要数量"]
        try:
            data = read_entry_source(self, "新規部品要求（工程順不要）", labels, aliases, ("部品表",), paste=paste)
            if data is None: return
            mapping = TargetMappingDialog(data, labels, aliases,
                {"production_no", "assembly_process", "part_no", "quantity"}, "部品要求 列対応（工程順不要）", self)
            if not mapping.exec(): return
            rows = mapping.mapped_rows()
            valid, errors = preview_file_parts(self.db.conn, rows)
            if not valid:
                QMessageBox.information(self, "登録可能な明細なし", "\n".join(f"データ{i}行目：{msg}" for i, msg in errors) or "データがありません。")
                return
            review = QDialog(self); review.setWindowTitle("新規部品要求の登録確認"); review.resize(1050, 650)
            layout = QVBoxLayout(review)
            note = QLabel(f"追加 {len(valid)}件／対象外 {len(errors)}件。既存部品・手配は更新しません。工程展開は登録後に行ってください。製番・組立工程IDは既存の生産計画と完全一致が必要です。")
            note.setWordWrap(True); layout.addWidget(note)
            table = QTableWidget(len(valid), 9)
            table.setHorizontalHeaderLabels(["データ行", *labels.values()])
            table.setEditTriggers(QAbstractItemView.NoEditTriggers)
            for i, (line, oid, prod, assembly, values) in enumerate(valid):
                for j, value in enumerate((line, prod, assembly, *values)):
                    table.setItem(i, j, QTableWidgetItem(str(value)))
            layout.addWidget(table)
            if errors:
                err = QTableWidget(len(errors), 2); err.setHorizontalHeaderLabels(["対象外データ行", "理由"])
                err.setEditTriggers(QAbstractItemView.NoEditTriggers); err.horizontalHeader().setStretchLastSection(True)
                for i, (line, msg) in enumerate(errors):
                    err.setItem(i, 0, QTableWidgetItem(str(line))); err.setItem(i, 1, QTableWidgetItem(msg))
                layout.addWidget(err)
            buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
            buttons.button(QDialogButtonBox.Ok).setText("表示された登録可能行を追加")
            buttons.accepted.connect(review.accept); buttons.rejected.connect(review.reject); layout.addWidget(buttons)
            if not review.exec(): return
            ids = insert_file_parts(self.db.conn, rows, valid)
        except (PartEntryError, sqlite3.Error, ValueError, OSError, ImportError) as exc:
            QMessageBox.warning(self, "部品取り込みエラー", str(exc)); return
        self.current_bulk_id = None; self.current_part_id = ids[0]
        self.prod.blockSignals(True); self.prod.setCurrentText("すべて"); self.prod.blockSignals(False)
        self.search.blockSignals(True); self.search.clear(); self.search.blockSignals(False)
        self.on_change()
        QMessageBox.information(self, "部品取り込み完了", f"新規部品要求 {len(ids)}件を登録しました。対象外 {len(errors)}件。")

    def show_requirements(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("製番横断・部品所要量検索")
        dlg.resize(1250, 650)
        layout = QVBoxLayout(dlg)
        note = QLabel("部品表の必要数量を表示します。残所要量・手配数量・引当数量ではありません。検索によるDB更新はありません。標準合計LTは現行の品番工程マスタの合計、計画合計LTは現カレンダーで数えた登録済み工程の稼働日数の合計です。過去の計算方式は識別できません。納品期限は集結日の直前稼働日です。\n初期検索は本日～本日です。期間制限を外すには各日付の「指定なし」を選択してください。条件クリアで全期間を表示します。")
        note.setWordWrap(True); layout.addWidget(note)
        filters = QGridLayout(); fields = {}
        for i, (key, label) in enumerate((("production_no", "製番"), ("series", "機種"), ("assembly", "組立工程／マスタID"), ("part", "品番・品名"))):
            field = QLineEdit(); fields[key] = field
            filters.addWidget(QLabel(label), i//2, (i%2)*2)
            filters.addWidget(field, i//2, (i%2)*2+1)
        start = DateField()
        end = DateField()
        today = date.today().isoformat()
        for field in (start, end):
            field.unset.setText("指定なし")
            field.unset.toggled.connect(field.editor.setDisabled)
            field.set_iso(today)
            field.editor.setEnabled(True)
        filters.addWidget(QLabel("部品集結日 From"), 2, 0); filters.addWidget(start, 2, 1)
        filters.addWidget(QLabel("To"), 2, 2); filters.addWidget(end, 2, 3)
        layout.addLayout(filters)
        bar = QHBoxLayout(); search = QPushButton("検索"); clear = QPushButton("条件クリア")
        detail = QPushButton("選択部品の工程別日程"); detail.setEnabled(False)
        bar.addWidget(search); bar.addWidget(clear); bar.addWidget(detail); bar.addStretch(); layout.addLayout(bar)
        summary = QLabel(); layout.addWidget(summary)
        table = QTableWidget(0, 19)
        table.setHorizontalHeaderLabels(["製番", "機種", "組立工程", "工程マスタID", "品番", "品名", "必要数量", "図番", "材質", "部品集結日", "計画状態", "手配工程数", "未手配以外の工程数", "工程着手予定日", "計画合計LT（現稼働日）", "日程状態（現基準）", "納品期限（現基準）", "標準合計LT（日）", "標準LT参照状態"])
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setAlternatingRowColors(True)
        header = table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.Interactive)
        table.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        table.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
        layout.addWidget(table, 1)
        schedules = {}
        calendar_snapshot = None
        def reload():
            nonlocal calendar_snapshot
            schedules.clear(); detail.setEnabled(False)
            try:
                rows = search_requirements(self.db.conn, **{k:v.text() for k,v in fields.items()}, date_from=start.iso() or None, date_to=end.iso() or None)
                calendar_snapshot = WorkingCalendar.load(self.db.conn)
                schedules.update(load_requirement_schedules(self.db.conn, (r[0] for r in rows)))
                standard_lts = load_standard_lead_times(self.db.conn, (r[5] for r in rows))
            except (ValueError, sqlite3.Error) as exc:
                table.setRowCount(0); summary.setText("検索失敗：条件を確認してください。")
                QMessageBox.warning(dlg, "検索エラー", str(exc)); return
            table.setSortingEnabled(False); table.setRowCount(len(rows))
            for i, r in enumerate(rows):
                pid, oid, prod, series, assembly, part, name, qty, drawing, material, due, state, master, count, progressed = r
                vals = [prod, series, assembly, format_assembly_master_id(master) if master is not None else "未連携", part, name, qty, drawing, material, due or "未設定", state, count, progressed]
                planned_start, total_lt, schedule_state = summarize_requirement_schedule(schedules[pid], due, calendar_snapshot)
                deadline = requirement_delivery_deadline(due, calendar_snapshot)
                vals.extend([planned_start or "未設定", total_lt if total_lt is not None else "—", schedule_state, deadline.isoformat() if deadline else "—"])
                standard_lt, standard_state = standard_lts[part]
                vals.extend([standard_lt if standard_lt is not None else "—", standard_state])
                for j, val in enumerate(vals):
                    item = QTableWidgetItem()
                    item.setData(Qt.DisplayRole, val if val is not None else "")
                    if j == 0: item.setData(Qt.UserRole, pid)
                    table.setItem(i,j,item)
            table.setSortingEnabled(True)
            detail.setEnabled(selected_part() in schedules)
            period = f"{start.iso() or '指定なし'} ～ {end.iso() or '指定なし'}" if start.iso() or end.iso() else "全期間（未設定日を含む）"
            summary.setText(f"部品表明細：{len(rows)}件 ／ 製番：{len({r[2] for r in rows})}件 ／ 集結日未設定：{sum(not r[10] for r in rows)}件 ／ 検索期間：{period}")
        def selected_part():
            row = table.currentRow()
            item = table.item(row, 0) if row >= 0 else None
            return item.data(Qt.UserRole) if item is not None else None
        def show_detail():
            pid = selected_part()
            if pid not in schedules:
                return
            row = table.currentRow()
            sub = QDialog(dlg)
            sub.setWindowTitle("工程別計画日程")
            sub.resize(950, 440)
            sublayout = QVBoxLayout(sub)
            context = QLabel(" / ".join(table.item(row, col).text() for col in (0, 2, 4, 5)))
            context.setWordWrap(True); sublayout.addWidget(context)
            explanation = QLabel("登録済み計画日程を表示します。一覧の合計LTは通常手配のみ、詳細では追加手配も表示します。検索時のカレンダーで各工程の着手日～計画納期（両端を含む）の稼働日数を集計します。工程間の空白期間は含みません。過去の計算方式・標準LTを復元するものではありません。未設定の日程は補完しません。")
            explanation.setWordWrap(True); sublayout.addWidget(explanation)
            steps = schedules[pid]
            grid = QTableWidget(len(steps), 8)
            grid.setHorizontalHeaderLabels(["工程順", "区分", "加工内容", "発注先", "着手予定日", "計画納期", "LT（現稼働日）", "手配種別"])
            grid.setEditTriggers(QAbstractItemView.NoEditTriggers)
            grid.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
            for i, step in enumerate(steps):
                lt = operation_working_days(step, calendar_snapshot)
                values = [*step[:4], step[4] or "未設定", step[5] or "未設定", lt if lt is not None else "—", f"追加 #{step[7]} / {step[8]}個" if step[6] else "通常"]
                for j, value in enumerate(values):
                    item = QTableWidgetItem(); item.setData(Qt.DisplayRole, value if value is not None else "")
                    grid.setItem(i, j, item)
            grid.resizeColumnsToContents(); sublayout.addWidget(grid)
            if not steps:
                sublayout.addWidget(QLabel("手配工程が登録されていません。"))
            close_detail = QDialogButtonBox(QDialogButtonBox.Close)
            close_detail.rejected.connect(sub.reject); sublayout.addWidget(close_detail)
            sub.exec()
        table.itemSelectionChanged.connect(lambda: detail.setEnabled(selected_part() in schedules))
        detail.clicked.connect(show_detail)
        def reset():
            for field in fields.values(): field.clear()
            start.set_iso(None); end.set_iso(None); reload()
        search.clicked.connect(reload); clear.clicked.connect(reset)
        for field in fields.values(): field.returnPressed.connect(reload)
        close = QDialogButtonBox(QDialogButtonBox.Close); close.rejected.connect(dlg.reject); layout.addWidget(close)
        reload()
        # Size once on opening; subsequent searches preserve user-adjusted widths.
        table.resizeColumnsToContents()
        dlg.exec()

    def choose_schedule_scope(self):
        scopes = ["全製番の全部品", "製番全体の部品", "組立工程単位の部品", "選択した部品のみ"]
        scope, ok = QInputDialog.getItem(self, "部品日程の試算", "試算範囲（試算だけではDBを変更しません）", scopes, 0, False)
        if not ok:
            return
        if scope == scopes[3]:
            self.preview_part_schedule()
        else:
            self.preview_batch_schedule(assembly_only=(scope == scopes[2]), all_productions=(scope == scopes[0]))

    def preview_batch_schedule(self, assembly_only=False, all_productions=False):
        numbers = sorted({r["production_no"] for r in self.db.list_parts()})
        if not numbers:
            QMessageBox.information(self, "一括試算", "対象部品がありません。")
            return
        number = None
        if not all_productions:
            current = self.prod.currentText()
            if current not in numbers and self.current_part_id is not None:
                part = next((r for r in self.db.list_parts() if r["id"] == self.current_part_id), None)
                if part:
                    current = part["production_no"]
            number, ok = QInputDialog.getItem(self, "部品日程の一括試算", "対象製番", numbers, numbers.index(current) if current in numbers else 0, False)
            if not ok:
                return
        assembly = None
        if assembly_only and not all_productions:
            parts = [r for r in self.db.list_parts() if r["production_no"] == number]
            assemblies = sorted({r["assembly_process"] for r in parts})
            if not assemblies:
                QMessageBox.information(self, "一括試算", "対象組立工程に部品がありません。")
                return
            selected = next((r["assembly_process"] for r in parts if r["id"] == self.current_part_id), None)
            assembly, ok = QInputDialog.getItem(self, "組立工程単位の試算", "対象組立工程", assemblies, assemblies.index(selected) if selected in assemblies else 0, False)
            if not ok:
                return
        try:
            results = preview_production_procurement(self.db.conn, number, assembly)
        except (ProcurementScheduleError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "一括試算できません", str(exc))
            return
        dlg = QDialog(self); dlg.setWindowTitle("全製番部品日程の一括試算・反映" if all_productions else ("組立工程別部品日程の一括試算・反映" if assembly_only else "製番別部品日程の一括試算・反映")); dlg.resize(1200, 650)
        layout = QVBoxLayout(dlg)
        counts = {k: sum(r["status"] == k for r in results) for k in ("計算成功", "要確認", "計算不可")}
        layout.addWidget(QLabel(f"製番：{'全製番' if all_productions else number} / " + (f"組立工程：{assembly} / " if assembly_only else "全組立工程 / ") + f"全{len(results)}部品 / " + " / ".join(f"{k} {v}件" for k,v in counts.items())))
        note = QLabel("自社標準カレンダーで逆算し、最終納期は部品集結日の直前稼働日とします。検索・状態フィルタに関係なく選択範囲の全登録部品を試算します。上段で部品を選択すると下段に工程明細を表示します。適合マスタが複数ある場合は自動選択しません。選択した部品のみの試算で指定してください。確定時のみ選択した計算成功部品の日程を更新します。手配状態・実績は変更しません。")
        note.setWordWrap(True); layout.addWidget(note)
        summary = QTableWidget(len(results), 11)
        summary.setHorizontalHeaderLabels(["反映", "製番", "組立工程", "品番", "品名", "部品集結日", "参照マスタ", "初回着手", "最終納期", "判定", "理由"])
        summary.setEditTriggers(QAbstractItemView.NoEditTriggers)
        summary.setSelectionBehavior(QTableWidget.SelectRows); summary.setSelectionMode(QTableWidget.SingleSelection)
        for i, r in enumerate(results):
            plan = r["plan"]
            vals = [r["production_no"], r["assembly"], r["part_no"], r["part_name"], r["target"], r["master"], plan[0][6] if plan else "", plan[-1][7] if plan else "", r["status"], r["reason"]]
            for j, value in enumerate(vals):
                cell = QTableWidgetItem(str(value)); cell.setToolTip(str(value)); summary.setItem(i, j+1, cell)
            check = QTableWidgetItem()
            eligible = r['status'] == '計算成功'
            check.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | (Qt.ItemIsUserCheckable if eligible else Qt.NoItemFlags))
            check.setCheckState(Qt.Checked if eligible else Qt.Unchecked)
            summary.setItem(i, 0, check)
        summary.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        summary.horizontalHeader().setSectionResizeMode(10, QHeaderView.Stretch)
        detail = QTableWidget(0, 10)
        detail.setHorizontalHeaderLabels(["工程順", "手配区分", "加工内容", "発注先・作業区", "標準LT（日）", "既存納期", "試算開始", "試算納期", "状態", "既存着手予定"])
        detail.setEditTriggers(QAbstractItemView.NoEditTriggers)
        detail.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        def show_detail():
            idx = summary.currentRow()
            plan = results[idx]["plan"] if 0 <= idx < len(results) else []
            detail.setRowCount(len(plan))
            for i, row in enumerate(plan):
                for j, value in enumerate(row):
                    detail.setItem(i, j, QTableWidgetItem(str(value)))
        summary.itemSelectionChanged.connect(show_detail)
        split = QSplitter(Qt.Vertical); split.addWidget(summary); split.addWidget(detail); layout.addWidget(split, 1)
        if results:
            summary.selectRow(0); show_detail()
        controls = QHBoxLayout()
        select_all = QPushButton("反映可能な全件を選択")
        clear_all = QPushButton("全選択解除")
        selected_label = QLabel()
        controls.addWidget(select_all); controls.addWidget(clear_all); controls.addWidget(selected_label); controls.addStretch()
        layout.insertLayout(layout.indexOf(split), controls)
        buttons = QDialogButtonBox(QDialogButtonBox.Close); buttons.rejected.connect(dlg.reject)
        apply_btn = buttons.addButton("選択部品を一括反映", QDialogButtonBox.ActionRole)
        def selected_results():
            return [r for i, r in enumerate(results) if summary.item(i, 0).flags() & Qt.ItemIsUserCheckable and summary.item(i, 0).checkState() == Qt.Checked]
        def update_count(*args):
            count = len(selected_results())
            selected_label.setText(f"反映対象：{count}部品")
            apply_btn.setEnabled(count > 0)
        def set_all(checked):
            for i in range(len(results)):
                cell = summary.item(i, 0)
                if cell.flags() & Qt.ItemIsUserCheckable:
                    cell.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        select_all.clicked.connect(lambda: set_all(True))
        clear_all.clicked.connect(lambda: set_all(False))
        summary.itemChanged.connect(update_count)
        update_count()
        def apply_batch():
            chosen = selected_results()
            if not chosen:
                return
            if QMessageBox.question(dlg, "一括反映確認", f"選択した{len(chosen)}部品の着手予定日・納期を更新します。既存日付も変更対象です。対象外の部品、手配状態、実績は変更しません。実行しますか？", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            try:
                part_count, step_count = apply_production_procurement(self.db.conn, chosen)
            except (ProcurementScheduleError, sqlite3.Error) as exc:
                QMessageBox.warning(dlg, "一括反映できません", str(exc) + "\n更新は取り消されました。再試算してください。")
                return
            dlg.accept()
            self.on_change()
            self.load_processes()
            QMessageBox.information(self, "一括反映完了", f"確認対象：{len(chosen)}部品 / 更新：{part_count}部品・{step_count}工程 / 変更なし：{len(chosen)-part_count}部品。\n変更なしの部品は既存日程を維持しました。対象外の部品は変更していません。")
        apply_btn.clicked.connect(apply_batch)
        layout.addWidget(buttons)
        dlg.exec()

    def preview_part_schedule(self):
        if self.current_part_id is None:
            QMessageBox.information(self, "部品日程の試算", "左側から対象部品を選択してください。")
            return
        part_id = self.current_part_id
        part = next((r for r in self.db.list_parts() if r["id"] == part_id), None)
        if not part:
            return
        masters = self.db.matching_route_masters(part["part_no"])
        if not masters:
            QMessageBox.warning(self, "部品日程の試算", "対象品番の工程マスタがありません。")
            return
        labels = [f'{m["id"]} / {m["route_name"]}' for m in masters]
        selected, ok = QInputDialog.getItem(self, "部品日程の試算", "参照する品番工程マスタ", labels, 0, False)
        if not ok:
            return
        try:
            master_id = masters[labels.index(selected)]["id"]
            expected = prepare_procurement_schedule(self.db.conn, part_id, master_id)
            context, plan, _ = expected
        except (ProcurementScheduleError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "試算できません", str(exc))
            return
        dlg = QDialog(self); dlg.setWindowTitle("部品日程の試算"); dlg.resize(1080, 420)
        layout = QVBoxLayout(dlg)
        label = QLabel(f"製番：{context[1]} / 組立工程：{context[2]} / 品番：{context[0]} / 部品集結日：{context[3]}")
        label.setWordWrap(True); layout.addWidget(label)
        note = QLabel("稼働日計算（自社標準カレンダー）。最終納期は部品集結日の直前稼働日。開始日と完了日を含み、工程間の追加余裕なし。確定時のみ着手予定・納期を更新します。手配状態、出庫予定、実績は変更しません。変更対象に手配済み・実績ありの工程が含まれる場合は反映できません。")
        note.setWordWrap(True); layout.addWidget(note)
        table = QTableWidget(len(plan), 10)
        table.setHorizontalHeaderLabels(["工程順", "区分", "加工内容", "発注先", "標準LT（日）", "既存納期", "試算開始", "試算納期", "状態", "既存着手予定"])
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        for i, row in enumerate(plan):
            for j, value in enumerate(row):
                table.setItem(i, j, QTableWidgetItem(str(value)))
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        table.horizontalHeader().setStretchLastSection(True); layout.addWidget(table)
        buttons = QDialogButtonBox(QDialogButtonBox.Close); buttons.rejected.connect(dlg.reject)
        apply_btn = buttons.addButton("手配工程へ反映", QDialogButtonBox.ActionRole)
        def apply_plan():
            if QMessageBox.question(dlg, "反映確認", "対象部品の着手予定日と納期を試算値で更新します。既存の日付も変更対象です。実行しますか？", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            try:
                count = apply_procurement_schedule(self.db.conn, part_id, master_id, expected)
            except (ProcurementScheduleError, sqlite3.Error) as exc:
                QMessageBox.warning(dlg, "反映できません", str(exc))
                return
            dlg.accept()
            self.on_change()
            self.load_processes()
            QMessageBox.information(self, "反映完了", f"{count}工程の日程を更新しました。手配状態・出庫予定・実績は変更していません。")
        apply_btn.clicked.connect(apply_plan)
        layout.addWidget(buttons); dlg.exec()

    def apply_part_master(self):
        scopes = ["製番全体の部品", "組立工程単位の部品", "選択した部品のみ"]
        scope, ok = QInputDialog.getItem(self, "品番工程マスタで展開", "適用範囲", scopes, 0, False)
        if not ok: return
        parts = self.db.list_parts()
        current = next((p for p in parts if p['id'] == self.current_part_id), None)
        part_id = master_id = None
        if scope == scopes[2]:
            if current is None:
                QMessageBox.information(self, "工程マスタ適用", "左側から対象部品を選択してください。")
                return
            part_id = current['id']
            number, assembly = current['production_no'], current['assembly_process']
            masters = self.db.matching_route_masters(current['part_no'])
            if len(masters) > 1:
                labels = [f"{m['route_name']}（ID:{m['id']}）" for m in masters]
                selected, ok = QInputDialog.getItem(self, "工程マスタ適用", "適用するマスタ", labels, 0, False)
                if not ok: return
                master_id = masters[labels.index(selected)]['id']
        else:
            numbers = sorted({p['production_no'] for p in parts})
            if not numbers:
                QMessageBox.information(self, "一括展開", "対象部品がありません。")
                return
            default = current['production_no'] if current else self.prod.currentText()
            choices = ["全製番（すべて）"] + numbers if scope == scopes[0] else numbers
            number, ok = QInputDialog.getItem(self, "一括展開", "対象製番", choices, 0 if scope == scopes[0] else (numbers.index(default) if default in numbers else 0), False)
            if not ok: return
            if scope == scopes[0] and number == "全製番（すべて）": number = None
            assembly = None
            if scope == scopes[1]:
                assemblies = sorted({p['assembly_process'] for p in parts if p['production_no'] == number})
                default = current['assembly_process'] if current and current['production_no'] == number else None
                assembly, ok = QInputDialog.getItem(self, "一括展開", "対象組立工程", assemblies, assemblies.index(default) if default in assemblies else 0, False)
                if not ok: return
        try:
            results = preview_expansion(self.db.conn, number, assembly, part_id=part_id, master_id=master_id)
        except (ExpansionError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "一括展開", str(exc)); return
        dlg = QDialog(self); dlg.setWindowTitle("品番工程マスタの一括展開"); dlg.resize(1100, 650)
        layout = QVBoxLayout(dlg)
        layout.addWidget(QLabel(f"製番：{number or '全製番'} / 組立工程：{assembly if assembly is not None else '全工程'} / 全{len(results)}部品"))
        note = QLabel("検索・状態フィルタに関係なく指定範囲を対象にします。不足工程のみ追加し、既存工程は維持します。空の初期手配のみ置換可能です。工程競合・進行済みは個別確認してください。")
        note.setWordWrap(True); layout.addWidget(note)
        force_box = QCheckBox("既存工程を削除してマスタから再展開する（強制）"); layout.addWidget(force_box)
        table = QTableWidget(len(results), 9)
        table.setHorizontalHeaderLabels(["適用", "製番", "組立工程", "品番", "品名", "マスタ", "追加工程数", "判定", "理由"])
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectRows); table.setSelectionMode(QTableWidget.SingleSelection)
        selection_boxes = []
        def populate():
            selection_boxes.clear()
            table.blockSignals(True)
            table.setRowCount(len(results))
            for i,r in enumerate(results):
                eligible = bool(r['action'])
                check = QCheckBox()
                check.setEnabled(eligible)
                check.setChecked(eligible and not force_box.isChecked())
                holder = QWidget(); check_layout = QHBoxLayout(holder)
                check_layout.setContentsMargins(4, 0, 4, 0)
                check_layout.setAlignment(Qt.AlignCenter); check_layout.addWidget(check)
                table.setCellWidget(i, 0, holder)
                selection_boxes.append(check)
                check.clicked.connect(lambda _checked, row=i: table.selectRow(row))
                for j,v in enumerate([r['production_no'],r['assembly'],r['part_no'],r['part_name'],r['master'],len(r['steps']) if eligible else 0,r['status'],r['reason']],1):
                    cell=QTableWidgetItem(str(v)); cell.setToolTip(str(v)); table.setItem(i,j,cell)
            table.blockSignals(False)
        populate()
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents); table.horizontalHeader().setStretchLastSection(True)
        controls=QHBoxLayout(); all_btn=QPushButton("展開可能な全件を選択"); none_btn=QPushButton("全選択解除"); count=QLabel()
        controls.addWidget(all_btn); controls.addWidget(none_btn); controls.addWidget(count); controls.addStretch(); layout.addLayout(controls)
        detail=QTableWidget(0,6); detail.setHorizontalHeaderLabels(["工程順","区分","加工内容","発注先","標準LT","備考"]); detail.setEditTriggers(QAbstractItemView.NoEditTriggers); detail.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents); detail.horizontalHeader().setStretchLastSection(True)
        def show_detail(*args):
            i=table.currentRow(); steps=results[i]['steps'] if 0<=i<len(results) and results[i]['action'] else []
            detail.setRowCount(len(steps))
            for j,step in enumerate(steps):
                for k,key in enumerate(('process_order','procurement_type','processing_details','vendor','lead_time_days','notes')):
                    detail.setItem(j,k,QTableWidgetItem(str(step[key])))
        table.currentCellChanged.connect(show_detail)
        split=QSplitter(Qt.Vertical); split.addWidget(table); split.addWidget(detail); layout.addWidget(split,1)
        if results: table.selectRow(0); show_detail()
        buttons=QDialogButtonBox(QDialogButtonBox.Close); buttons.rejected.connect(dlg.reject); apply_btn=buttons.addButton("選択部品を一括展開",QDialogButtonBox.ActionRole); layout.addWidget(buttons)
        def chosen():
            return [r for i,r in enumerate(results) if r['action'] and selection_boxes[i].isChecked()]
        def update(*args):
            rows=chosen(); count.setText(f"対象：{len(rows)}部品 / {sum(len(r['steps']) for r in rows)}工程 / 初期手配置換 {sum(r['action']=='replace' for r in rows)}件 / 強制再展開 {sum(r['action']=='force' for r in rows)}件"); apply_btn.setEnabled(bool(rows))
        def set_all(value):
            for i,r in enumerate(results):
                if r['action']: selection_boxes[i].setChecked(value)
            update()
        all_btn.clicked.connect(lambda: set_all(True)); none_btn.clicked.connect(lambda: set_all(False)); update()
        for check in selection_boxes: check.toggled.connect(update)
        def change_mode(enabled):
            nonlocal results
            try:
                results = preview_expansion(self.db.conn, number, assembly, force=enabled, part_id=part_id, master_id=master_id)
            except (ExpansionError, sqlite3.Error) as exc:
                QMessageBox.warning(dlg,"一括展開",str(exc)); dlg.reject(); return
            note.setText("強制再展開：既存工程・計画日程・発注先・備考を削除します。対象を選択してください（全件選択も可能）。業務状態の制限は解除されます。関連する製作指示・実績は別テーブルに残ります。" if enabled else "通常展開：不足工程のみ追加し、既存工程を維持します。")
            populate()
            for check in selection_boxes: check.toggled.connect(update)
            all_btn.setText("強制再展開可能な全件を選択" if enabled else "展開可能な全件を選択")
            show_detail(); update()
        force_box.toggled.connect(change_mode)
        def apply():
            rows=chosen()
            if not rows: return
            forced = [r for r in rows if r['action']=='force']
            message = f"{len(rows)}部品を展開します。空の初期手配置換：{sum(r['action']=='replace' for r in rows)}件。"
            if forced:
                message += f"\n強制再展開：{len(forced)}部品、削除する既存工程：{sum(len(r['old']) for r in forced)}件。計画日程・発注先・備考・発注状態・指示／回答納期・入荷情報等も失われます。別テーブルの製作指示・加工実績等は残り、不整合が生じる可能性があります。"
                details = "\n".join(f"{r['production_no']} / {r['assembly']} / {r['part_no']}：{len(r['old'])}工程削除 → {len(r['steps'])}工程追加／{r['reason']}" for r in forced)
            review = QMessageBox(dlg); review.setWindowTitle("一括展開確認")
            review.setIcon(QMessageBox.Warning if forced else QMessageBox.Question)
            review.setText(message + "\n実行しますか？")
            if forced: review.setDetailedText(details)
            review.setStandardButtons(QMessageBox.Yes | QMessageBox.No); review.setDefaultButton(QMessageBox.No)
            if review.exec() != QMessageBox.Yes: return
            if forced:
                final = QDialog(dlg); final.setWindowTitle("強制再展開の最終確認")
                final_layout = QVBoxLayout(final)
                warning = QLabel("既存工程を削除します。通常の操作では取り消せません。関連する別テーブルの情報は残ります。\n本当に実行しますか？")
                warning.setWordWrap(True); final_layout.addWidget(warning)
                confirm = QCheckBox("影響を理解し、自身の判断で強制再展開を実行します。")
                final_layout.addWidget(confirm)
                final_buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
                execute = final_buttons.addButton("強制再展開を実行", QDialogButtonBox.AcceptRole)
                execute.setEnabled(False); execute.setAutoDefault(False)
                cancel = final_buttons.button(QDialogButtonBox.Cancel); cancel.setDefault(True)
                confirm.toggled.connect(execute.setEnabled)
                final_buttons.accepted.connect(final.accept); final_buttons.rejected.connect(final.reject)
                final_layout.addWidget(final_buttons)
                if not final.exec() or not confirm.isChecked(): return
            try:
                n,steps,replaced=apply_expansion(self.db.conn,rows)
            except (ExpansionError,sqlite3.Error) as exc:
                QMessageBox.warning(dlg,"一括展開できません",str(exc)+"\n更新は取り消されました。"); return
            dlg.accept(); self.on_change(); self.load_processes()
            QMessageBox.information(self,"一括展開完了",f"{n}部品・{steps}工程を展開しました。置換（初期手配・強制）：{replaced}件。")
        apply_btn.clicked.connect(apply); dlg.exec()

    def add_part_requirements(self):
        order_id = None
        if self.current_part_id is not None:
            row = self.db.conn.execute("SELECT production_order_id FROM parts WHERE id=?", (self.current_part_id,)).fetchone()
            if row: order_id = row[0]
        ids = show_manual_part_entry(self, self.db, order_id, self.prod.currentText(),
                                     on_additional=self.add_additional_from_order)
        if ids:
            self.current_bulk_id = None
            self.current_part_id = ids[0]
            self.prod.blockSignals(True); self.prod.setCurrentText("すべて"); self.prod.blockSignals(False)
            self.search.blockSignals(True); self.search.clear(); self.search.blockSignals(False)
            self.on_change()
            QMessageBox.information(self, "部品追加完了", f"新規部品要求 {len(ids)}件を登録しました。")

    def issue_work_orders_batch(self):
        from work_order_issue import supply_choices, issue_batch, issue_status
        scopes = ["表示中の手配対象すべて", "選択した製番全体", "選択した組立工程", "選択した部品のみ"]
        scope, ok = QInputDialog.getItem(self, "一括発行", "対象範囲", scopes, 0, False)
        if not ok: return
        rows = supply_list_rows(self.db.conn, self.db.list_parts())
        key = self._selected_row_id(self.parts)
        current = next((r for r in rows if r['id']==key), None)
        if scope == scopes[0]:
            ids = {self.parts.item(i,0).data(Qt.UserRole) for i in range(self.parts.rowCount()) if not self.parts.isRowHidden(i)}
            rows = [r for r in rows if r['id'] in ids]
        elif current is None:
            QMessageBox.warning(self,"一括発行","手配対象を選択してください。"); return
        elif scope == scopes[1]:
            rows = [r for r in rows if r['production_no']==current['production_no']]
        elif scope == scopes[2]:
            rows = [r for r in rows if r['production_no']==current['production_no'] and r['assembly_process']==current['assembly_process']]
        else:
            rows = [current]
        candidates = [(r,c) for r in rows for c in supply_choices(self.db.conn,r['id'])]
        dlg = QDialog(self); dlg.setWindowTitle("製作指示の一括発行"); dlg.resize(1150,600)
        layout = QVBoxLayout(dlg)
        layout.addWidget(QLabel("発行可能な経路を選択してください。番号は編集できます。指示数量は手配数量の全数です。計画納期未設定など不備のある経路は部品日程の試算または個別発行画面で修正してください。"))
        table = QTableWidget(len(candidates),11); table.setHorizontalHeaderLabels(["発行","製番","組立工程","品番","経路","手配数量","指示済数量","未指示数量","指示数量","製作指示番号","判定・理由"])
        controls=[]
        from uuid import uuid4
        for i,(r,(k,source,remaining,ops,error)) in enumerate(candidates):
            check=QCheckBox(); check.setEnabled(not error); check.setChecked(not error); table.setCellWidget(i,0,check)
            for j,value in [(1,r['production_no']),(2,r['assembly_process']),(3,r['part_no']),(4, f"{'追加手配' if k.kind.endswith('additional') else '通常手配'} / ID:{k.route_id or k.source_id}"),(5,source['quantity'] if source else "—"),(6,source['quantity']-remaining if source else "—"),(7,remaining if source else "—"),(10,issue_status(source,remaining,error))]:
                item=QTableWidgetItem(str(value)); item.setFlags(item.flags() & ~Qt.ItemIsEditable); table.setItem(i,j,item)
            qty=QSpinBox(); qty.setRange(0,0) if error else qty.setRange(remaining,remaining); qty.setValue(0 if error else remaining); qty.setEnabled(False); table.setCellWidget(i,8,qty)
            number=QLineEdit('' if error else 'WO-'+uuid4().hex[:12].upper()); number.setEnabled(not error); table.setCellWidget(i,9,number)
            controls.append((check,qty,number,k,source))
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents); table.horizontalHeader().setStretchLastSection(True); layout.addWidget(table)
        buttons=QDialogButtonBox(QDialogButtonBox.Cancel); run=buttons.addButton("選択した経路を発行",QDialogButtonBox.AcceptRole); layout.addWidget(buttons)
        buttons.rejected.connect(dlg.reject)
        def submit():
            entries=[(k,source,no.text(),qty.value(),'') for check,qty,no,k,source in controls if check.isChecked()]
            if not entries: return
            if QMessageBox.question(dlg,"一括発行",f"{len(entries)}件の製作指示を発行しますか？",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes: return
            try: issued=issue_batch(self.db.conn,entries)
            except (ValueError,sqlite3.Error) as exc:
                QMessageBox.warning(dlg,"一括発行中止（全件未更新）",str(exc)); return
            dlg.accept(); self.on_change(); QMessageBox.information(self,"一括発行",f"{len(issued)}件を発行しました。")
        run.clicked.connect(submit); dlg.exec()

    def issue_work_order(self):
        from work_order_issue_ui import show_issue_dialog
        key = self._selected_row_id(self.parts)
        selected = self.parts.selectionModel().selectedRows(0)
        if key is None or not selected or self.parts.isRowHidden(selected[0].row()):
            QMessageBox.information(self, "製作指示", "左側の一覧から手配対象を選択してください。")
            return
        try:
            oid = show_issue_dialog(self, self.db.conn, key, edit_step=self.edit_issue_step, add_step=self.add_issue_step)
        except (ValueError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "製作指示", str(exc)); return
        if oid is not None:
            self.on_change()
            self.work_order_issued.emit(oid)

    def edit_issue_step(self, key, pid, parent):
        row = self.db.get_procurement(pid)
        if (row is None or row["part_id"] != key.source_id
                or row["route_id"] != key.route_id
                or bool(row["is_additional"]) != (key.kind == "individual_additional")):
            QMessageBox.warning(parent, "手配工程", "対象工程が変更されました。再確認してください。")
            return
        dlg = ProcurementDialog(self.db, row, parent)
        if dlg.exec():
            try:
                notice = self.db.save_procurement(dlg.data(), pid, sync_tree_start=True)
                if notice: QMessageBox.information(parent, "製作指示連携", notice)
            except (ProcurementConflict, sqlite3.Error) as exc:
                QMessageBox.warning(parent, "手配工程を更新できません", str(exc)); return
            self.on_change()
            self.refresh(); self.load_processes()

    def add_issue_step(self, key, parent):
        if key.kind != "individual": return
        dlg = ProcurementDialog(self.db, parent=parent, part_id=key.source_id)
        if dlg.exec():
            try:
                self.db.save_procurement(dlg.data())
            except (ProcurementConflict, sqlite3.Error) as exc:
                QMessageBox.warning(parent, "手配工程を登録できません", str(exc)); return
            self.on_change()
            self.refresh(); self.load_processes()

    def add_additional_item(self):
        selected = self.parts.selectionModel().selectedRows(0)
        key = self._selected_row_id(self.parts)
        if key is None or not selected or self.parts.isRowHidden(selected[0].row()):
            QMessageBox.information(self, "追加手配", "左側の一覧から対象部品を選択してください。"); return
        if key < 0:
            self.open_additional_for_bulk(-key)
        else:
            self.open_additional_for_part(key)

    def open_additional_for_bulk(self, oid):
        try:
            source = bulk_source(self.db.conn, oid)
            route = json.loads(source[4])[2]
        except (ValueError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "追加手配", str(exc)); return
        part = dict(id=oid, production_no=source[1], assembly_process="まとめ手配", part_no=source[2], part_name="", quantity=source[3])
        steps = [dict(id=r[0],process_order=r[0],procurement_type=r[1],processing_details=r[2],vendor=r[3]) for r in route]
        if AdditionalProcurementDialog(self.db, part, steps, self, bulk_expected=source).exec():
            self.current_bulk_id = oid
            self.current_part_id = None
            self.on_change()
            self.refresh()

    def add_additional_from_order(self, order_id, parent):
        # Select from the actual destination, independent of the main table filter.
        ids = {r[0] for r in self.db.conn.execute(
            'SELECT id FROM parts WHERE production_order_id=?', (order_id,))}
        candidates = [r for r in self.db.list_parts() if r['id'] in ids]
        if not candidates:
            QMessageBox.information(parent, "追加手配", "この製番・組立工程には登録済み部品がありません。"); return
        labels = [f"{r['part_no']} / {r['part_name']}" for r in candidates]
        label, ok = QInputDialog.getItem(parent, "既存部品の追加手配", "対象部品", labels, 0, False)
        if ok:
            self.open_additional_for_part(candidates[labels.index(label)]['id'], parent)

    def open_additional_for_part(self, key, parent=None):
        owner = parent if parent is not None else self
        part = next((r for r in self.db.list_parts() if r['id'] == key), None)
        if part is None: return
        steps = [r for r in self.db.list_procurements(key) if not r['is_additional']]
        if not steps:
            QMessageBox.information(owner, "追加手配", "複製元の通常工程がありません。通常工程のない部品への追加手配は後続対応です。"); return
        dlg = AdditionalProcurementDialog(self.db, part, steps, owner)
        if dlg.exec():
            self.current_bulk_id = None
            self.current_part_id = key
            self.prod.blockSignals(True); self.prod.setCurrentText("すべて"); self.prod.blockSignals(False)
            self.search.blockSignals(True); self.search.clear(); self.search.blockSignals(False)
            self.on_change()

    def add_item(self):
        if self.current_bulk_id is not None: return
        selected = self.parts.selectionModel().selectedRows(0)
        part_id = self._selected_row_id(self.parts)
        if (part_id is None or part_id <= 0 or not selected
                or self.parts.isRowHidden(selected[0].row())):
            QMessageBox.information(self,"手配追加","左側の一覧から対象部品を選択してください。"); return
        try:
            dlg=ProcurementDialog(self.db,parent=self,part_id=part_id)
        except ValueError as exc:
            QMessageBox.information(self,"手配追加",str(exc)); return
        if dlg.exec():
            try: self.db.save_procurement(dlg.data())
            except ProcurementConflict as exc: QMessageBox.warning(self,"手配競合",str(exc)); return
            except sqlite3.IntegrityError: QMessageBox.warning(self,"登録エラー","同じ部品に同じ工程順が登録されています。"); return
            self.on_change()
            self.refresh(); self.load_processes()

    def edit_item(self,*_):
        pid=self.selected_id()
        if pid is None: return
        dlg=ProcurementDialog(self.db,self.db.get_procurement(pid),self)
        if dlg.exec():
            try:
                notice = self.db.save_procurement(dlg.data(),pid,sync_tree_start=True)
                if notice: QMessageBox.information(self,"製作指示連携",notice)
            except ProcurementConflict as exc: QMessageBox.warning(self,"手配競合",str(exc)); return
            except sqlite3.IntegrityError: QMessageBox.warning(self,"更新エラー","同じ部品に同じ工程順が登録されています。"); return
            self.on_change()
            self.refresh(); self.load_processes()

    def delete_item(self):
        pid=self.selected_id()
        if pid is None: return
        row = self.db.get_procurement(pid)
        mode = getattr(self.db, "admin_mode", None)
        if row is not None and row['is_additional'] and mode is not None and mode.enabled:
            from procurement_cleanup import additional_removal_preview, admin_remove_additional
            choices = ["追加手配全体（全工程・追加数量・登録情報）", "選択工程のみ"]
            choice, ok = QInputDialog.getItem(self, "管理者：追加手配削除", "削除範囲を選択してください。", choices, 0, False)
            if not ok: return
            try:
                preview = additional_removal_preview(self.db.conn, pid, whole_route=choice == choices[0])
                rows = preview['rows']
                targets = rows if preview['whole_route'] else [r for r in rows if r['id']==pid]
                details = "\n".join(f"{r['process_order']}工程：{r['processing_details']} / {r['vendor']} / {r['status']}" for r in targets)
                quantity = rows[0]['additional_quantity']
                scope = f"追加手配全体・追加数量 {quantity} 個・理由・起案者・承認者・備考" if preview['whole_route'] else f"選択工程のみ（追加数量 {quantity} 個は維持）"
                msg = f"削除範囲：{scope}\n対象部品ID：{row['part_id']} / 追加経路ID：{row['route_id']}\n削除工程数：{len(targets)}\n{details}\n\n対象工程の日程・進行記録も削除します。通常手配・他の追加手配は維持します。\nこの操作は取り消せません。削除しますか？"
                if QMessageBox.question(self, "管理者：追加手配削除の最終確認", msg, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes: return
                admin_remove_additional(self.db.conn, preview, mode=mode, confirmed=True)
            except (ProcurementConflict, sqlite3.Error) as exc:
                QMessageBox.warning(self, "手配情報保護", str(exc)); return
            self.on_change(); self.refresh(); self.load_processes()
            return
        if QMessageBox.question(self,"削除確認","選択した手配工程を削除しますか？")==QMessageBox.Yes:
            try: self.db.delete_procurement(pid)
            except (ProcurementConflict, sqlite3.Error) as exc: QMessageBox.warning(self,"手配情報保護",str(exc)); return
            self.on_change()


class ProgressTreeWidget(QWidget):
    """進捗と停止原因を視覚的に追跡するドリルダウン画面。"""
    individual_work_order_requested = Signal(int, int)

    STATUS_PROGRESS = STANDARD_PROGRESS

    def __init__(self, db: Database, on_change):
        super().__init__(); self.db=db; self.on_change=on_change
        root=QVBoxLayout(self)
        bar=QHBoxLayout()
        self._supply_focus = None  # signed supply key
        self._drilldown_order_id = None  # 製番だけでなく組立工程まで区別する生産計画ID
        self.production_filter=QComboBox(); self.production_filter.addItem("すべて")
        self.mode_filter=QComboBox(); self.mode_filter.addItems(["すべて","要対応のみ","未完了のみ"])
        self.search=QLineEdit(); self.search.setPlaceholderText("製番・部品・加工内容・発注先を検索")
        expand_btn=_mes_action_button(QPushButton("すべて展開")); collapse_btn=_mes_action_button(QPushButton("折りたたむ")); refresh_btn=_mes_action_button(QPushButton("更新"))
        bar.addWidget(QLabel("製番")); bar.addWidget(self.production_filter); bar.addWidget(QLabel("表示")); bar.addWidget(self.mode_filter)
        bar.addWidget(QLabel("検索")); bar.addWidget(self.search,1); bar.addWidget(expand_btn); bar.addWidget(collapse_btn); bar.addWidget(refresh_btn)
        root.addLayout(bar)
        scope_bar=QHBoxLayout()
        self.drilldown_label=QLabel("")
        self.drilldown_clear_btn=_mes_action_button(QPushButton("絞り込みを解除"))
        self.drilldown_label.setStyleSheet("font-weight:bold; color:#b45309; padding:4px;")
        self.drilldown_label.hide(); self.drilldown_clear_btn.hide()
        scope_bar.addWidget(self.drilldown_label,1); scope_bar.addWidget(self.drilldown_clear_btn)
        root.addLayout(scope_bar)
        guide=QLabel("①生産計画 → ②部品 → ③停止工程 → ④発注先・状態 の順にクリックすると、右側に原因が表示されます。部品・製番は通常手配進捗、個別工程は工程進捗です。状態・実績は参照専用です。")
        guide.setWordWrap(True); guide.setStyleSheet("padding:6px; font-weight:bold;"); root.addWidget(guide)

        splitter=QSplitter(Qt.Horizontal)
        self.tree=ImmediateTooltipTree(); self.tree.setColumnCount(6)
        self.tree.setHeaderLabels(["生産計画／部品／工程", "状態", "進捗", "目標・納期", "発注先", "判定"])
        self.tree.header().setSectionResizeMode(0,QHeaderView.Stretch)
        for col in range(1,6): self.tree.header().setSectionResizeMode(col,QHeaderView.ResizeToContents)
        self.tree.setAlternatingRowColors(True); self.tree.setSelectionMode(QTreeWidget.SingleSelection)
        splitter.addWidget(self.tree)

        detail=QWidget(); dl=QVBoxLayout(detail); dl.setContentsMargins(8,0,0,0)
        self.detail_title=QLabel("項目を選択してください"); self.detail_title.setStyleSheet("font-size:20px; font-weight:bold; padding:8px;")
        self.detail_progress=QProgressBar(); self.detail_progress.setRange(0,100); self.detail_progress.setFormat("進捗 %p%")
        self.detail_progress.setMinimumHeight(28)
        self.detail_status=QLabel("-"); self.detail_status.setStyleSheet("font-size:16px; font-weight:bold; padding:8px;")
        cause_box=QGroupBox("停止原因／次に確認すること"); cg=QVBoxLayout(cause_box)
        self.detail_cause=QLabel("左側のツリーから生産計画または部品を選択してください。")
        self.detail_cause.setWordWrap(True); self.detail_cause.setTextInteractionFlags(Qt.TextSelectableByMouse); cg.addWidget(self.detail_cause)
        info_box=QGroupBox("選択項目の詳細"); ig=QGridLayout(info_box); self.detail_fields={}
        for i,key in enumerate(["種別","製番","組立工程","品番","工程順","加工内容","発注先","納期","状態","判定","備考", *QUANTITY_LABELS, *DELIVERY_LABELS]):
            val=QLabel("-"); val.setWordWrap(True); val.setTextInteractionFlags(Qt.TextSelectableByMouse); self.detail_fields[key]=val
            ig.addWidget(QLabel(key),i,0); ig.addWidget(val,i,1)
        self.edit_btn=_mes_action_button(QPushButton("この手配工程の計画情報を編集"), "primary"); self.edit_btn.setEnabled(False); self.edit_btn.clicked.connect(self.edit_selected)
        dl.addWidget(self.detail_title); dl.addWidget(self.detail_progress); dl.addWidget(self.detail_status)
        self.work_order_btn=_mes_action_button(QPushButton("製作指示で実績・物流を更新…"), "primary")
        self.work_order_btn.setEnabled(False); self.work_order_btn.clicked.connect(self.open_selected_work_order)
        dl.addWidget(self.work_order_btn); dl.addWidget(self.edit_btn); dl.addWidget(cause_box); dl.addWidget(info_box); dl.addStretch()
        splitter.addWidget(detail); splitter.setStretchFactor(0,5); splitter.setStretchFactor(1,2)
        root.addWidget(splitter,1)
        self.summary=QLabel(); self.summary.setStyleSheet("font-weight:bold; padding:6px;"); root.addWidget(self.summary)

        self.production_filter.currentTextChanged.connect(self.on_manual_filter_change); self.mode_filter.currentTextChanged.connect(self.on_manual_filter_change); self.search.textChanged.connect(self.apply_search)
        self.drilldown_clear_btn.clicked.connect(self.clear_drilldown)
        expand_btn.clicked.connect(self.tree.expandAll); collapse_btn.clicked.connect(self.tree.collapseAll); refresh_btn.clicked.connect(self.refresh)
        self.tree.itemDoubleClicked.connect(self.edit_procurement); self.tree.itemSelectionChanged.connect(self.update_detail)

    @classmethod
    def procurement_progress(cls,status): return cls.STATUS_PROGRESS.get(status or "未手配",0)
    @staticmethod
    def target_date(row): return row["parts_completion_date"] or row["parts_issue_start_date"]
    @classmethod
    def judgement(cls,row,completed=False):
        if completed and row["procurement_type"] == "社内製作": return "完了","green"
        status=row["procurement_status"]
        if not row["procurement_id"]: return "手配なし","darkorange"
        if status=="出庫済": return "完了","green"
        due=row["procurement_due_date"]; target=cls.target_date(row); today=date.today().isoformat()
        if due and due<today: return "納期超過","red"
        if due and target and due>target: return "目標超過","red"
        if status=="未手配": return "未手配","darkorange"
        if not due: return "納期未設定","darkorange"
        return "進行中","blue"
    @staticmethod
    def make_progress_bar(value):
        bar=QProgressBar(); bar.setRange(0,100); bar.setValue(value); bar.setFormat(f"{value}%"); bar.setMaximumHeight(22)
        return bar

    def on_manual_filter_change(self, _value=None):
        """手動フィルターを優先し、ダッシュボードからの一時絞り込みを解除する。"""
        self._supply_focus = None
        self._drilldown_order_id = None
        self.drilldown_label.hide(); self.drilldown_clear_btn.hide()
        self.refresh()

    def clear_drilldown(self):
        """対象工程を絞った一時表示から、元の全体一覧に戻る。"""
        self._supply_focus = None
        self._drilldown_order_id = None
        self.production_filter.blockSignals(True)
        self.mode_filter.blockSignals(True)
        try:
            self.production_filter.setCurrentText("すべて")
            self.mode_filter.setCurrentText("すべて")
        finally:
            self.production_filter.blockSignals(False)
            self.mode_filter.blockSignals(False)
        self.search.clear()
        self.drilldown_label.hide(); self.drilldown_clear_btn.hide()
        self.refresh()

    def refresh(self):
        selected_item = self.tree.currentItem()
        selected_procurement = (selected_item.data(0, Qt.UserRole+1)
            if selected_item is not None and selected_item.data(0, Qt.UserRole) == "procurement" else None)
        restored_item = None
        rows=self.db.progress_tree_rows(); bulk_orders, covered=bulk_progress_view(self.db.conn)
        bulk_execution=bulk_execution_index(self.db.conn)
        from bulk_allocation import allocation_index
        allocation_counts=allocation_index(self.db.conn)
        from bulk_issue import issue_index
        issued_counts=issue_index(self.db.conn)
        completed_ids = completed_procurement_ids(self.db.conn)
        procurement_rows = self.db.list_procurements()
        part_summaries = normal_part_progress_index(
            rows, procurement_rows, completed_ids, self.STATUS_PROGRESS,
            started_procurement_ids(self.db.conn), covered, issued_counts)
        order_progress = order_progress_index(rows, part_summaries)
        additional_parts = {r["part_id"] for r in procurement_rows if r["is_additional"]}
        actual_attention = attention_index(self.db.conn, (r["procurement_id"] for r in rows), date.today())
        def tree_judgement(row):
            flags = actual_attention.get(row["procurement_id"])
            if flags is not None:
                return attention_judgement(flags, DashboardWidget.procurement_judgement(row), row["procurement_id"] in completed_ids)
            label, color = self.judgement(row, row["procurement_id"] in completed_ids)
            return label, color, label in ("納期超過", "目標超過", "未手配", "手配なし", "納期未設定")
        values=sorted({r["production_no"] for r in rows} | {o["number"] for o in bulk_orders}); current=self.production_filter.currentText()
        self.production_filter.blockSignals(True); self.production_filter.clear(); self.production_filter.addItem("すべて"); self.production_filter.addItems(values); self.production_filter.setCurrentText(current if current in values else "すべて"); self.production_filter.blockSignals(False)
        selected=self.production_filter.currentText()
        if selected!="すべて": rows=[r for r in rows if r["production_no"]==selected]
        if self._drilldown_order_id is not None:
            rows=[r for r in rows if r["order_id"] == self._drilldown_order_id]
        if self._supply_focus is not None:
            rows, bulk_orders = filter_supply_focus(rows, bulk_orders, self._supply_focus)
        mode=self.mode_filter.currentText(); self.tree.clear(); orders={}; parts={}; total_proc=completed_proc=problem_proc=0
        for row in rows:
            # 一時絞り込みでは問題のある工程だけ残し、正常部品・正常工程を出さない。
            if self._drilldown_order_id is not None:
                if (row["part_id"] in covered and not row["is_additional"]) or row["procurement_id"] is None or not tree_judgement(row)[2]:
                    continue
            oid=row["order_id"]
            if oid not in orders:
                item=QTreeWidgetItem([f'▾ {row["production_no"]}  {row["assembly_process"]}',f'{row["series"]} / {row["order_state"]}',"",row["parts_completion_date"] or row["order_due_date"] or "","",""])
                item.setData(0,Qt.UserRole,"order"); item.setData(0,Qt.UserRole+1,oid); self.tree.addTopLevelItem(item); orders[oid]={"item":item,"progress":[],"problems":[]}
            pid=row["part_id"]
            if pid is None: continue
            if pid not in parts:
                item=QTreeWidgetItem([f'   ▾ {row["part_no"]}  {row["part_name"]}  ×{int(row["quantity"] or 0)}',"部品","",self.target_date(row) or "","",""])
                item.setData(0,Qt.UserRole,"part"); item.setData(0,Qt.UserRole+1,pid); item.setData(0,Qt.UserRole+2,oid); orders[oid]["item"].addChild(item); parts[pid]={"item":item,"progress":[],"problems":[],"order_id":oid}
            if pid in covered:
                info=parts[pid]; supply=covered[pid]
                if not info.get("covered"):
                    info["covered"]=True
                    info["item"].setText(1,"まとめ手配対象")
                    text=bulk_execution_text(supply["number"],supply["quantity"],bulk_execution.get(supply["id"],[]))
                    link=QTreeWidgetItem([f'供給元：{supply["number"]}',"まとめ手配","",supply["due"],"","引当状況は組立実績で確認"])
                    link.setData(0,Qt.UserRole,"bulk_reference")
                    link.setData(0,Qt.UserRole+3,{"message":text})
                    info["item"].addChild(link)
                # Preserve visibility of historical individual records, never offer an edit route here.
                if row["procurement_id"] is not None and not row["is_additional"]:
                    ref=QTreeWidgetItem([f'参考・旧個別工程 {row["process_order"]}: {row["processing_details"]}',row["procurement_status"] or "","",row["procurement_due_date"] or "",row["vendor"] or "","参照のみ"])
                    ref.setData(0,Qt.UserRole,"bulk_reference")
                    ref.setData(0,Qt.UserRole+3,{"message":"構成元の個別工程記録です。まとめ手配の進捗ではありません。"})
                    info["item"].addChild(ref)
                if not row["is_additional"]: continue
            if row["procurement_id"] is None: continue
            progress=projected_progress(self.procurement_progress(row["procurement_status"]), row["procurement_id"] in completed_ids); judge,color,problem=tree_judgement(row)
            total_proc+=1; completed_proc+=progress==100; problem_proc+=problem
            if row["is_additional"]: parts[pid]["has_additional"] = True
            parts[pid]["progress"].append(progress)
            if mode=="要対応のみ" and not problem: continue
            if mode=="未完了のみ" and progress==100: continue
            mark="⚠" if problem else "✔" if progress==100 else "▶"
            description = procurement_stage_label(row["procurement_type"],row["processing_details"])
            item=QTreeWidgetItem([f'      {mark} {row["process_order"]}: {description}',f'{row["procurement_type"]} / {projected_status(row["procurement_type"],row["procurement_status"],row["procurement_id"] in completed_ids)}',"",row["procurement_due_date"] or "",row["vendor"] or "",judge])
            item.setData(0,Qt.UserRole,"procurement"); item.setData(0,Qt.UserRole+1,row["procurement_id"]); item.setData(0,Qt.UserRole+2,pid)
            if row["is_additional"]:
                item.setText(0, additional_label(row)+" / "+item.text(0).strip())
                item.setToolTip(0, additional_detail(row))
                parts[pid]["has_additional"] = True
            item.setData(0,Qt.UserRole+3,{"manufacturing_completed":row["procurement_id"] in completed_ids,"production_no":row["production_no"],"assembly_process":row["assembly_process"],"part_no":row["part_no"],"part_name":row["part_name"],"process_order":row["process_order"],"processing_details":display_processing_content(row["procurement_type"],row["processing_details"]),"stage_label":description,"notes":row["procurement_notes"],"vendor":row["vendor"],"due":row["procurement_due_date"],"status":projected_status(row["procurement_type"],row["procurement_status"],row["procurement_id"] in completed_ids),"judge":judge,"progress":progress})
            item.setForeground(5,_mes_status_qcolor(color)); parts[pid]["item"].addChild(item); self.tree.setItemWidget(item,2,self.make_progress_bar(progress))
            if row["procurement_id"] == selected_procurement:
                restored_item = item
            if problem: parts[pid]["problems"].append(f'{procurement_stage_label(row["procurement_type"],row["processing_details"])}：{judge}（{row["vendor"] or "発注先未設定"}）')
        for pid,info in parts.items():
            item=info["item"]
            if mode!="すべて" and item.childCount()==0: item.parent().removeChild(item); continue
            summary = part_summaries[pid]
            progress = summary.percent
            extra = " / 追加手配あり（別管理）" if pid in additional_parts else ""
            item.setText(1, "通常手配：" + summary.status)
            if info.get("covered"):
                qty = next((d["quantity"] for d in covered[pid]["demands"] if d["part_id"]==pid),0)
                allocated = allocation_counts.get(pid,0)
                issued = issued_counts.get(pid,0)
                note = f"引当 {allocated}/{qty}個 / 出庫 {issued}/{qty}個"
            else:
                note = summary.status
            item.setText(5, note + extra + (f' / 要対応 {len(info["problems"])}件' if info["problems"] else ""))
            if progress is None:
                item.setData(0, Qt.UserRole+3, {"message": note + extra + "。供給元・引当・出庫実績を確認してください。"})
            else:
                item.setData(0, Qt.UserRole+3, {"progress":progress,"problems":info["problems"]})
                self.tree.setItemWidget(item,2,self.make_progress_bar(progress))
                item.setForeground(5,_mes_status_qcolor('red' if info["problems"] else 'green' if progress==100 else 'blue'))
            orders[info["order_id"]]["problems"].extend(info["problems"])
        for oid,info in orders.items():
            item=info["item"]
            if mode!="すべて" and item.childCount()==0:
                idx=self.tree.indexOfTopLevelItem(item)
                if idx>=0:self.tree.takeTopLevelItem(idx)
                continue
            progress = order_progress[oid]
            if progress is None:
                item.setText(5,"通常手配進捗：未確定（まとめ手配の出庫を確認）")
                item.setData(0,Qt.UserRole+3,{"message":"未出庫のまとめ手配要求を含み、通常手配進捗は未確定です。\n"+'\n'.join(info["problems"])})
                continue
            item.setData(0,Qt.UserRole+3,{"progress":progress,"problems":info["problems"]})
            self.tree.setItemWidget(item,2,self.make_progress_bar(progress))
            item.setText(5,f'要対応 {len(info["problems"])}件' if info["problems"] else ('通常手配100%（出庫済）' if progress==100 else '通常手配進行中'))
            item.setForeground(5,_mes_status_qcolor('red' if info["problems"] else 'green' if progress==100 else 'blue'))
        normal_count=self.tree.topLevelItemCount(); bulk_count=0
        if self._drilldown_order_id is None:
            for supply in bulk_orders:
                if selected not in ("すべて",supply["number"]): continue
                executions=bulk_execution.get(supply["id"],[])
                execution_text=bulk_execution_text(supply["number"],supply["quantity"],executions)
                top=QTreeWidgetItem([f'{supply["number"]}  まとめ手配',"製作指示あり" if executions else "計画登録済み","",supply["due"],"","引当状況は組立実績で確認"])
                top.setData(0,Qt.UserRole,"bulk_reference")
                top.setData(0,Qt.UserRole+1,-supply["id"])
                top.setData(0,Qt.UserRole+3,{"message":execution_text})
                self.tree.addTopLevelItem(top); bulk_count+=1
                part=QTreeWidgetItem([f'{supply["part"]}  {supply["name"]}  ×{supply["quantity"]}',"手配計画","",supply["due"],"","引当状況は組立実績で確認"])
                part.setData(0,Qt.UserRole,"bulk_reference"); top.addChild(part)
                for execution in executions:
                    actual=QTreeWidgetItem([f'製作指示：{execution.number}',f'工程完了 {execution.completed}/{execution.total}',"",supply["due"],"",f'納品 {execution.delivered}個／引当状況は組立実績で確認'])
                    actual.setData(0,Qt.UserRole,"bulk_reference")
                    actual.setData(0,Qt.UserRole+3,{"message":bulk_execution_text(supply["number"],supply["quantity"],[execution])})
                    part.addChild(actual)
                    for seq,name,state,completed_on in execution.operation_states:
                        op=QTreeWidgetItem([f'{seq}: {name}',state,"",completed_on or "","","製作指示の実績"])
                        op.setData(0,Qt.UserRole,"bulk_reference")
                        actual.addChild(op)
                for seq,typ,details,vendor,lt,notes in supply["steps"]:
                    step=QTreeWidgetItem([f'{seq}: {details}',f'{typ} / 参考工程',"","",vendor,"計画"])
                    step.setData(0,Qt.UserRole,"bulk_reference")
                    step.setData(0,Qt.UserRole+3,{"message":f'登録時の参考工程。標準LT：{lt}日。実際の発注・加工状態ではありません。\n{notes or ""}'})
                    part.addChild(step)
                for addition in supply["additions"]:
                    child=QTreeWidgetItem([f'追加手配 ×{addition["quantity"]}',"供給計画","","","","実績未連携"])
                    child.setData(0,Qt.UserRole,"bulk_reference")
                    child.setData(0,Qt.UserRole+3,{"message":bulk_addition_detail(addition)})
                    child.setToolTip(0,bulk_addition_detail(addition)); part.addChild(child)
                    for seq,typ,details,vendor,lt,notes in addition['steps']:
                        step=QTreeWidgetItem([f'{seq}: {details}',f'{typ} / 参考工程',"","",vendor,"計画"])
                        step.setData(0,Qt.UserRole,"bulk_reference"); step.setToolTip(0,bulk_addition_detail(addition)); child.addChild(step)
                for d in supply["demands"]:
                    demand=QTreeWidgetItem([f'供給対象：{d["number"]} / {d["assembly"]} ×{d["quantity"]}',"供給予定","",d["due"],"",f'引当 {allocation_counts.get(d["part_id"],0)}/{d["quantity"]}個'])
                    demand.setData(0,Qt.UserRole,"bulk_reference"); part.addChild(demand)
        self.summary.setText(f'表示: 生産計画 {normal_count}件 / まとめ製番 {bulk_count}件 / 個別手配工程 {total_proc}件 / 完了 {completed_proc}件 / 要対応 {problem_proc}件（まとめ手配の引当状況は組立実績で確認）')
        self.tree.expandToDepth(1); self.apply_search()
        if restored_item is not None and not any(x.isHidden() for x in (restored_item, restored_item.parent(), restored_item.parent().parent())):
            self.tree.expandItem(restored_item.parent().parent())
            self.tree.expandItem(restored_item.parent())
            self.tree.setCurrentItem(restored_item)
            self.tree.scrollToItem(restored_item)
        self.update_detail()

    def focus_supply(self, key: int) -> bool:
        """Show the exact demand or consolidated supply, including all its steps."""
        rows = self.db.progress_tree_rows()
        bulk_orders, _ = bulk_progress_view(self.db.conn)
        target_rows, target_bulk = filter_supply_focus(rows, bulk_orders, key)
        if not target_rows and not target_bulk:
            return False
        target = target_rows[0] if target_rows else target_bulk[0]
        number = target["production_no"] if key > 0 else target["number"]
        self._drilldown_order_id = None
        self._supply_focus = key
        widgets = (self.production_filter, self.mode_filter, self.search)
        previous = [w.blockSignals(True) for w in widgets]
        try:
            if self.production_filter.findText(number) < 0:
                self.production_filter.addItem(number)
            self.production_filter.setCurrentText(number)
            self.mode_filter.setCurrentText("すべて")
            self.search.clear()
        finally:
            for w, state in zip(widgets, previous):
                w.blockSignals(state)
        self.drilldown_label.setText(f"手配対象からの絞り込み：製番 {number}")
        self.drilldown_label.show(); self.drilldown_clear_btn.show()
        self.refresh()
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            candidates = [top] if key < 0 else [top.child(j) for j in range(top.childCount())]
            for item in candidates:
                if item.data(0, Qt.UserRole + 1) == key:
                    top.setExpanded(True); item.setExpanded(True)
                    self.tree.setCurrentItem(item); self.tree.scrollToItem(item)
                    self.update_detail()
                    return True
        return False

    def focus_procurement(self, procurement_id: int) -> bool:
        """対象の製番×組立工程の要対応工程だけ表示し、元の手配IDを選択する。"""
        rows = self.db.progress_tree_rows()
        target = next((r for r in rows if r["procurement_id"] == procurement_id), None)
        if target is None:
            return False
        # order_idを使うことで同じ製番の別組立工程が混ざらない。
        self._supply_focus = None
        self._drilldown_order_id = target["order_id"]
        self.production_filter.blockSignals(True)
        self.mode_filter.blockSignals(True)
        self.search.blockSignals(True)
        try:
            self.production_filter.setCurrentText(target["production_no"])
            self.mode_filter.setCurrentText("要対応のみ")
            self.search.clear()
        finally:
            self.production_filter.blockSignals(False)
            self.mode_filter.blockSignals(False)
            self.search.blockSignals(False)
        self.drilldown_label.setText(
            f'ダッシュボードからの絞り込み：製番 {target["production_no"]} / '
            f'組立工程 {target["assembly_process"]} / 要対応工程のみ'
        )
        self.drilldown_label.show(); self.drilldown_clear_btn.show()
        self.refresh()
        for i in range(self.tree.topLevelItemCount()):
            order_item = self.tree.topLevelItem(i)
            for j in range(order_item.childCount()):
                part_item = order_item.child(j)
                for k in range(part_item.childCount()):
                    item = part_item.child(k)
                    if (item.data(0, Qt.UserRole) == "procurement"
                            and item.data(0, Qt.UserRole + 1) == procurement_id):
                        self.tree.expandItem(order_item)
                        self.tree.expandItem(part_item)
                        self.tree.setCurrentItem(item)
                        self.tree.scrollToItem(item)
                        self.update_detail()
                        return True
        # 表示中に判定が変わった場合も対象工程への移動は失敗扱いにせず、
        # 同じ製番・組立工程内で通常表示して対象を探す。
        self.mode_filter.blockSignals(True)
        try:
            self.mode_filter.setCurrentText("すべて")
        finally:
            self.mode_filter.blockSignals(False)
        self._drilldown_order_id = None
        self.drilldown_label.hide(); self.drilldown_clear_btn.hide()
        self.refresh()
        for i in range(self.tree.topLevelItemCount()):
            order_item = self.tree.topLevelItem(i)
            for j in range(order_item.childCount()):
                part_item = order_item.child(j)
                for k in range(part_item.childCount()):
                    item = part_item.child(k)
                    if item.data(0, Qt.UserRole + 1) == procurement_id and item.data(0, Qt.UserRole) == "procurement":
                        self.tree.expandItem(order_item); self.tree.expandItem(part_item)
                        self.tree.setCurrentItem(item); self.tree.scrollToItem(item)
                        self.update_detail()
                        return True
        return False

    def apply_search(self):
        term=normalize_header(self.search.text())
        for i in range(self.tree.topLevelItemCount()):
            order=self.tree.topLevelItem(i); order_visible=not term
            for j in range(order.childCount()):
                part=order.child(j); part_visible=not term
                for k in range(part.childCount()):
                    proc=part.child(k); visible=not term or term in normalize_header(' '.join(proc.text(c) for c in range(6))); proc.setHidden(not visible); part_visible=part_visible or visible
                if term and term in normalize_header(' '.join(part.text(c) for c in range(6))): part_visible=True; [part.child(k).setHidden(False) for k in range(part.childCount())]
                part.setHidden(not part_visible); order_visible=order_visible or part_visible
            if term and term in normalize_header(' '.join(order.text(c) for c in range(6))): order_visible=True; [order.child(j).setHidden(False) for j in range(order.childCount())]
            order.setHidden(not order_visible)
        if term:self.tree.expandAll()

    def update_detail(self):
        item=self.tree.currentItem()
        for v in self.detail_fields.values(): v.setText('-')
        self.edit_btn.setEnabled(False)
        self.work_order_btn.setEnabled(False)
        if not item:
            self.detail_title.setText('項目を選択してください'); self.detail_progress.setFormat('進捗 %p%'); self.detail_progress.setValue(0); self.detail_status.setText('-'); self.detail_cause.setText('左側のツリーから生産計画または部品を選択してください。'); return
        kind=item.data(0,Qt.UserRole); data=item.data(0,Qt.UserRole+3) or {}; progress=int(data.get('progress',0))
        self.work_order_btn.setEnabled(kind in ('part','procurement'))
        if kind=='bulk_reference' or 'message' in data:
            self.detail_title.setText(item.text(0)); self.detail_progress.setValue(0); self.detail_progress.setFormat('進捗未確定'); self.detail_status.setText(item.text(5) or item.text(1)); self.detail_cause.setText(data.get('message','供給計画の参照情報です。実績・引当は未確定です。')); return
        self.detail_progress.setFormat('工程進捗 %p%' if kind=='procurement' else '通常手配進捗 %p%')
        self.detail_progress.setValue(progress); self.detail_fields['種別'].setText({'order':'生産計画','part':'部品','procurement':'手配工程'}.get(kind,'-'))
        if kind=='procurement':
            self.detail_title.setText(f'{data.get("part_name","")} / {data.get("stage_label",data.get("processing_details",""))}'); self.detail_status.setText(f'{data.get("judge","-")} － {data.get("status","-")}')
            self.detail_cause.setText('この工程が現在の停止点です。発注先・納期・状態を確認してください。状態の変更は手配または製作指示から行います。' if data.get('judge') not in ('完了','進行中') else '工程は進行中です。次工程へ渡せる状態か確認してください。')
            if data.get('manufacturing_completed'):
                self.detail_cause.setText('製作指示の工程完了を参照しています。納品・入庫・良品数量は別の業務情報です。')
            investigation = investigation_text(self.db.conn, item.data(0, Qt.UserRole+1), date.today())
            if investigation:
                self.detail_cause.setText(investigation)
            mapping={'製番':'production_no','組立工程':'assembly_process','品番':'part_no','工程順':'process_order','加工内容':'processing_details','発注先':'vendor','納期':'due','状態':'status','判定':'judge','備考':'notes'}
            for label,key in mapping.items(): self.detail_fields[label].setText(str(data.get(key) or '-'))
            for label, value in {**quantity_labels(self.db.conn, item.data(0, Qt.UserRole+1)), **delivery_labels(self.db.conn, item.data(0, Qt.UserRole+1))}.items():
                self.detail_fields[label].setText(value)
            self.edit_btn.setEnabled(True)
            from supply_work_order_navigation import work_order_targets
            targets=work_order_targets(self.db.conn,item.data(0,Qt.UserRole+2),item.data(0,Qt.UserRole+1))
            if targets:
                self.detail_cause.setText(self.detail_cause.text() + '\n製作指示で実績・物流を更新できます。部品全体の物流は最終工程に連動します。')
        else:
            self.detail_title.setText(item.text(0).replace('▾','').strip()); problems=data.get('problems',[]); self.detail_status.setText(item.text(5) or '進行中')
            self.detail_cause.setText('\n'.join(f'• {p}' for p in problems[:8]) if problems else ('通常手配は出庫済です。不良・不足・追加手配は別途確認してください。' if progress==100 else '重大な遅延判定はありません。未完了工程を順に確認してください。'))
            if kind=='order':
                parts=item.text(0).replace('▾','').strip().split(); self.detail_fields['製番'].setText(parts[0] if parts else '-'); self.detail_fields['組立工程'].setText(parts[1] if len(parts)>1 else '-')
            elif kind=='part':
                text=item.text(0).replace('▾','').strip(); self.detail_fields['品番'].setText(text.split()[0] if text else '-')

    def open_selected_work_order(self):
        item=self.tree.currentItem()
        if item is None: return
        kind=item.data(0,Qt.UserRole)
        if kind=="procurement":
            self.individual_work_order_requested.emit(int(item.data(0,Qt.UserRole+2)),int(item.data(0,Qt.UserRole+1)))
        elif kind=="part":
            self.individual_work_order_requested.emit(int(item.data(0,Qt.UserRole+1)),0)

    def edit_selected(self):
        item=self.tree.currentItem()
        if item: self.edit_procurement(item,0)

    def edit_procurement(self,item,_column):
        if item.data(0,Qt.UserRole)!="procurement": return
        pid=item.data(0,Qt.UserRole+1); row=self.db.get_procurement(pid)
        if not row:return
        if not row["is_additional"] and row["part_id"] in bulk_progress_view(self.db.conn)[1]:
            QMessageBox.information(self,"まとめ手配対象","供給元のまとめ手配を確認してください。"); return
        dlg=ProcurementDialog(self.db,row,self,tree_edit=True)
        if dlg.exec():
            try:
                self.db.save_procurement(dlg.data(),pid,tree_plan_only=True)
            except ProcurementConflict as exc: QMessageBox.warning(self,"手配競合",str(exc)); return
            except sqlite3.IntegrityError: QMessageBox.warning(self,"更新エラー","同じ部品に同じ工程順が登録されています。"); return
            self.on_change()


class RouteMasterStepDialog(QDialog):
    def __init__(self, db: Database, master_id: int, row=None, parent=None):
        super().__init__(parent); self.db=db; self.master_id=master_id; self.setWindowTitle("品番別 工程マスタ")
        form=QFormLayout(self)
        self.order=QSpinBox(); self.order.setRange(0,9990); self.order.setSingleStep(10); self.order.setValue(10)
        self.original_type = row["procurement_type"] if row is not None else None
        self.original_details = row["processing_details"] if row is not None else None
        self.kind=QComboBox()
        for label, value in edit_choices(self.original_type, db.master_values("procurement_type")):
            self.kind.addItem(label, value)
        self.kind.setCurrentIndex(max(0, self.kind.findData(self.original_type or "")))
        self.details=QComboBox(); self.details.addItem(""); self.details.addItems(db.master_values("processing_details")); self.details.setEditable(True); self.details.setInsertPolicy(QComboBox.NoInsert)
        self.lead=QSpinBox(); self.lead.setRange(0,3650); self.notes=QTextEdit(); self.notes.setMaximumHeight(70)
        form.addRow("工程順",self.order); form.addRow("手配区分",self.kind); form.addRow("加工内容",self.details); self.vendor=setup_vendor_picker(self,db,form,"標準発注先・作業区"); form.addRow("標準LT（日）",self.lead); form.addRow("工程備考",self.notes)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel); buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); form.addRow(buttons)
        if row:
            self.order.setValue(row["process_order"]); self.details.setCurrentText(row["processing_details"]); self.vendor.setCurrentText(resolve_vendor_for_display(db.conn,row["vendor"])); self.lead.setValue(row["lead_time_days"]); self.notes.setPlainText(row["notes"])
        self.details.setEnabled(process_editable(self.kind.currentData()))
    def accept(self):
        if confirm_vendor_picker(self,self.db,self.vendor) and confirm_processing_picker(self,self.db,self.details,self.kind.currentData(),self.original_type,self.original_details):
            super().accept()
    def data(self):
        kind, details = edited_definition(self.kind.currentData(), self.details.currentText(), self.original_type, self.original_details)
        return {"route_master_id":self.master_id,"process_order":self.order.value(),"procurement_type":kind,"processing_details":details,"vendor":self.vendor.currentText().strip(),"lead_time_days":self.lead.value(),"notes":self.notes.toPlainText().strip()}


class VendorDialog(QDialog):
    def __init__(self, row=None, parent=None):
        super().__init__(parent); self.setWindowTitle("発注先・作業区マスタ")
        form=QFormLayout(self); self.code=QLineEdit(); self.name=QLineEdit(); self.notes=QTextEdit(); self.notes.setMaximumHeight(80)
        self.owner_kind=QComboBox(); self.owner_kind.addItems(["未設定","社内","社外"])
        form.addRow("コード",self.code); form.addRow("発注先・作業区名称",self.name); form.addRow("担当区分",self.owner_kind); form.addRow("備考",self.notes)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel); buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); form.addRow(buttons)
        if row: self.code.setText(row["vendor_code"]); self.name.setText(row["vendor_name"]); self.notes.setPlainText(row["notes"]); self.owner_kind.setCurrentText(row["owner_kind"] or "未設定")
    def classification(self): return "" if self.owner_kind.currentIndex()==0 else self.owner_kind.currentText()
    def data(self): return self.code.text().strip(),self.name.text().strip(),self.notes.toPlainText().strip()


class ChoiceMasterDialog(QDialog):
    def __init__(self, title, is_status=False, row=None, parent=None):
        super().__init__(parent); self.setWindowTitle(title); self.is_status=is_status
        form=QFormLayout(self); self.value=QLineEdit(); self.order=QSpinBox(); self.order.setRange(0,9999); self.order.setValue(100); self.progress=QSpinBox(); self.progress.setRange(0,100); self.progress.setSuffix(" %")
        form.addRow("名称",self.value); form.addRow("表示順",self.order)
        if is_status: form.addRow("進捗率",self.progress)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel); buttons.accepted.connect(self.accept); buttons.rejected.connect(self.reject); form.addRow(buttons)
        if row:
            self.value.setText(row["value"]); self.order.setValue(row["sort_order"])
            if is_status and row["progress_percent"] is not None:self.progress.setValue(row["progress_percent"])
            from common_progress_master import STANDARD_STATUSES, STATUS_PROGRESS, PROCUREMENT_TYPES
            if (row["category"]=="status" and row["value"] in (*STANDARD_STATUSES,*STATUS_PROGRESS)) or (row["category"]=="procurement_type" and row["value"] in PROCUREMENT_TYPES):
                self.value.setReadOnly(True)
                self.progress.setEnabled(False)
                if row["value"]=="着手中": self.progress.setSpecialValueText("工程進捗に連動")
    def data(self): return self.value.text().strip(),self.order.value(),self.progress.value() if self.is_status else None


class CommonMastersWidget(QWidget):
    INFO={"processing_details":("加工内容",False),"procurement_type":("手配区分",False),"status":("ステータス",True),"person":("人物",False)}
    def __init__(self,db,on_change):
        super().__init__(); self.db=db; self.on_change=on_change; self.tables={}; root=QVBoxLayout(self); self.tabs=QTabWidget(); root.addWidget(self.tabs); self._vendor_tab()
        for category,(label,is_status) in self.INFO.items():self._choice_tab(category,label,is_status)
    def _vendor_tab(self):
        page=QWidget(); lay=QVBoxLayout(page); bar=QHBoxLayout()
        for label,slot in (("追加",self.add_vendor),("編集",self.edit_vendor),("削除",self.delete_vendor),("CSV / Excel取り込み",self.import_vendors),("Excel貼り付け",self.paste_vendors)):
            kind = "danger" if "削除" in label else "primary" if "追加" in label or "登録" in label else "normal"
            b=_mes_action_button(QPushButton(label), kind); b.clicked.connect(slot); bar.addWidget(b)
        bar.addStretch(); lay.addLayout(bar); hint=QLabel("コードと名称は重複不可です。Excelの複数行を『コード／発注先・作業区名称／備考／担当区分（任意）』の順でコピーし、そのまま貼り付けできます。"); hint.setWordWrap(True); lay.addWidget(hint)
        self.vendor_table=QTableWidget(0,4); self.vendor_table.setHorizontalHeaderLabels(["コード","発注先・作業区名称","備考","担当区分"]); self.vendor_table.setSelectionBehavior(QTableWidget.SelectRows); self.vendor_table.setSelectionMode(QTableWidget.SingleSelection); self.vendor_table.horizontalHeader().setStretchLastSection(True); self.vendor_table.doubleClicked.connect(self.edit_vendor); lay.addWidget(self.vendor_table); self.tabs.addTab(page,"発注先・作業区")
    def _choice_tab(self,category,label,is_status):
        page=QWidget(); lay=QVBoxLayout(page); bar=QHBoxLayout()
        for text,slot in (("追加",lambda _=False,c=category:self.add_choice(c)),("編集",lambda _=False,c=category:self.edit_choice(c)),("削除",lambda _=False,c=category:self.delete_choice(c)),("CSV / Excel取り込み",lambda _=False,c=category:self.import_choices(c)),("Excel貼り付け",lambda _=False,c=category:self.paste_choices(c))):
            kind = "danger" if "削除" in text else "primary" if "追加" in text or "登録" in text else "normal"
            b=_mes_action_button(QPushButton(text), kind); b.clicked.connect(slot); bar.addWidget(b)
        bar.addStretch(); lay.addLayout(bar)
        if category in ("status","procurement_type"):
            hint=QLabel("標準ステータス・進捗率は業務ルールで固定。着手中は工程進捗から算出します。旧名称は過去データ用です。" if is_status else "新規手配・加工工程は標準3区分を使用します。旧区分は過去データ用です。標準値は表示順のみ変更できます。")
            hint.setWordWrap(True); lay.addWidget(hint)
        cols=[label,"表示順"]+(["進捗率"] if is_status else []); table=QTableWidget(0,len(cols)); table.setHorizontalHeaderLabels(cols); table.setSelectionBehavior(QTableWidget.SelectRows); table.setSelectionMode(QTableWidget.SingleSelection); table.horizontalHeader().setStretchLastSection(True); table.doubleClicked.connect(lambda _idx,c=category:self.edit_choice(c)); lay.addWidget(table); self.tables[category]=table; self.tabs.addTab(page,label)
    def selected_id(self,table):
        items=table.selectedItems(); return items[0].data(Qt.UserRole) if items else None
    def refresh(self):
        rows=self.db.list_vendors(); self.vendor_table.setRowCount(len(rows))
        for i,r in enumerate(rows):
            for c,v in enumerate([r["vendor_code"],r["vendor_name"],r["notes"],r["owner_kind"] or "未設定"]):
                item=QTableWidgetItem(str(v));
                if c==0:item.setData(Qt.UserRole,r["id"])
                self.vendor_table.setItem(i,c,item)
        for category,(label,is_status) in self.INFO.items():
            rows=self.db.list_choice_master(category); table=self.tables[category]; table.setRowCount(len(rows))
            for i,r in enumerate(rows):
                vals=[r["value"],r["sort_order"]]+([r["progress_percent"] if r["progress_percent"] is not None else ("25～69（変動）" if r["value"]=="着手中" else "—")] if is_status else [])
                for c,v in enumerate(vals):
                    item=QTableWidgetItem(str(v));
                    if c==0:item.setData(Qt.UserRole,r["id"])
                    table.setItem(i,c,item)
    def add_vendor(self):
        dlg=VendorDialog(parent=self)
        if dlg.exec():
            try:self.db.save_vendor(*dlg.data(),owner_kind=dlg.classification())
            except (sqlite3.IntegrityError,ValueError) as exc:QMessageBox.warning(self,"登録エラー",f"コードまたは名称が重複しています。\n{exc}");return
            self.on_change()
    def edit_vendor(self,*_):
        vid=self.selected_id(self.vendor_table); row=self.db.conn.execute("SELECT * FROM vendor_masters WHERE id=?",(vid,)).fetchone() if vid else None
        if not row:return
        dlg=VendorDialog(row,self)
        if dlg.exec():
            try:self.db.save_vendor(*dlg.data(),vendor_id=vid,owner_kind=dlg.classification())
            except (sqlite3.IntegrityError,ValueError) as exc:QMessageBox.warning(self,"更新エラー",f"コードまたは名称が重複しています。\n{exc}");return
            self.on_change()
    def delete_vendor(self):
        vid=self.selected_id(self.vendor_table)
        if vid and QMessageBox.question(self,"削除確認","発注先マスタを削除しますか？既存の手配データは変更されません。")==QMessageBox.Yes:self.db.delete_vendor(vid);self.on_change()
    def import_vendors(self):
        path,_=QFileDialog.getOpenFileName(self,"発注先マスタファイルを選択",str(APP_DIR),"表形式ファイル (*.csv *.xls *.xlsx)")
        if not path:return
        try:data=read_tabular_file(path,VENDOR_MASTER_HEADER_ALIASES,("発注先マスタ","発注先・作業区"))
        except Exception as exc:QMessageBox.critical(self,"読込エラー",str(exc));return
        dlg=ImportDialog(data,{"vendor_code":"コード","vendor_name":"発注先・作業区名称","notes":"備考","owner_kind":"担当区分"},VENDOR_MASTER_HEADER_ALIASES,{"vendor_code","vendor_name"},"発注先マスタ 列対応",self,master_update_option=True)
        if not dlg.exec():return
        skipped=[]
        added,updated,errors=self.db.upsert_vendor_rows(dlg.mapped_rows(),path,skip_existing=not dlg.update_existing.isChecked(),skipped=skipped); msg=f"追加 {added}件、更新 {updated}件、重複スキップ {len(skipped)}件。"+("\n"+"\n".join(skipped[:20]) if skipped else "")+(f"\n\n警告 {len(errors)}件\n"+"\n".join(errors[:12]) if errors else ""); QMessageBox.information(self,"取り込み結果",msg); self.on_change()
    def paste_vendors(self):
        dlg=QDialog(self)
        dlg.setWindowTitle("発注先・作業区マスタ：Excel貼り付け")
        dlg.resize(950,560)
        layout=QVBoxLayout(dlg)
        hint=QLabel("直接入力またはExcelから貼り付けてください。初期列順：コード／発注先・作業区名称／備考（任意）／担当区分（任意）。見出し行は省略できます。既存マスタは原則スキップします。")
        hint.setWordWrap(True); layout.addWidget(hint)
        editor=TabularEntryEditor(["コード","発注先・作業区名称","備考","担当区分"], fixed=True, aliases={h: VENDOR_MASTER_HEADER_ALIASES[k] for h,k in zip(("コード","発注先・作業区名称","備考","担当区分"),("vendor_code","vendor_name","notes","owner_kind"))})
        layout.addWidget(editor)
        update_existing=QCheckBox("既存も更新（未選択の場合は重複をスキップ）")
        layout.addWidget(update_existing)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("貼り付け内容を登録")
        parsed=[]
        def confirm():
            try:
                text=editor.toPlainText()
                if not text.strip():
                    raise ValueError("貼り付け欄にデータがありません。")
                delimiter="\t" if "\t" in text else ","
                rows=[]
                for line_no,cols in enumerate(csv.reader(io.StringIO(text),delimiter=delimiter,strict=True),1):
                    if not any(v.strip() for v in cols):
                        continue
                    if not 2<=len(cols)<=4:
                        raise ValueError(f"{line_no}行目：コード・名称・備考・担当区分の列数を確認してください。")
                    rows.append(dict(zip(("vendor_code","vendor_name","notes","owner_kind"),(v.strip() for v in cols+[""]*(4-len(cols))))))
                if rows and normalize_header(rows[0]["vendor_code"]) in {normalize_header(x) for x in VENDOR_MASTER_HEADER_ALIASES["vendor_code"]}:
                    rows=rows[1:]
                if not rows:
                    raise ValueError("登録対象がありません。")
            except (ValueError,csv.Error) as exc:
                QMessageBox.warning(dlg,"取り込みエラー",str(exc))
                return
            parsed.extend(rows)
            dlg.accept()
        buttons.accepted.connect(confirm)
        buttons.rejected.connect(dlg.reject)
        layout.addWidget(buttons)
        editor.setFocus()
        if not dlg.exec() or not parsed:
            return
        skipped=[]
        added,updated,errors=self.db.upsert_vendor_rows(parsed,"clipboard",skip_existing=not update_existing.isChecked(),skipped=skipped)
        QMessageBox.information(self,"貼り付け結果",f"追加 {added}件、更新 {updated}件、重複スキップ {len(skipped)}件、警告 {len(errors)}件。"+("\n"+"\n".join(skipped[:20]) if skipped else "")+("\n"+"\n".join(errors[:10]) if errors else ""))
        self.on_change()
    def add_choice(self,category):
        label,is_status=self.INFO[category]; dlg=ChoiceMasterDialog(label+"マスタ",is_status,parent=self)
        if dlg.exec():
            try:self.db.save_choice_master(category,*dlg.data())
            except (sqlite3.IntegrityError,ValueError) as exc:QMessageBox.warning(self,"登録エラー",f"同じ名称が既にあります。\n{exc}");return
            self.on_change()
    def edit_choice(self,category):
        table=self.tables[category]; iid=self.selected_id(table); row=self.db.conn.execute("SELECT * FROM choice_masters WHERE id=?",(iid,)).fetchone() if iid else None
        if not row:return
        label,is_status=self.INFO[category]; dlg=ChoiceMasterDialog(label+"マスタ",is_status,row,self)
        if dlg.exec():
            try:self.db.save_choice_master(category,*dlg.data(),item_id=iid)
            except (sqlite3.IntegrityError,ValueError) as exc:QMessageBox.warning(self,"更新エラー",f"同じ名称が既にあります。\n{exc}");return
            self.on_change()
    def delete_choice(self,category):
        iid=self.selected_id(self.tables[category])
        if iid and QMessageBox.question(self,"削除確認","選択したマスタ値を削除しますか？既存データは変更されません。")==QMessageBox.Yes:
            try: self.db.delete_choice_master(iid)
            except ValueError as exc: QMessageBox.warning(self,"削除エラー",str(exc)); return
            self.on_change()
    def import_choices(self,category):
        label,is_status=self.INFO[category]
        path,_=QFileDialog.getOpenFileName(self,label+"マスタファイルを選択",str(APP_DIR),"表形式ファイル (*.csv *.xls *.xlsx)")
        if not path:return
        try:
            headers=[label,"表示順"]+(["進捗率"] if is_status else [])
            aliases={h:[h] for h in headers}
            aliases[label].append("名称")
            data=read_tabular_file(path,aliases,(label+"マスタ",))
            from master_headers import choice_import_text
            content=choice_import_text(data.frame,headers)
        except Exception as exc:
            QMessageBox.warning(self,"取り込みエラー",str(exc));return
        self.paste_choices(category,initial_text=content)

    def paste_choices(self,category,*,initial_text=None):
        label,is_status=self.INFO[category]
        dlg=QDialog(self); dlg.setWindowTitle(label+"マスタ："+("ファイル取り込み確認" if initial_text is not None else "Excel貼り付け")); dlg.resize(800,560)
        layout=QVBoxLayout(dlg)
        headers=[label,"表示順"]+(["進捗率"] if is_status else [])
        hint=QLabel("直接入力またはExcelから貼り付けてください。初期列順："+ "／".join(headers)+"。見出し行と任意列は省略できます。")
        hint.setWordWrap(True); layout.addWidget(hint)
        editor=TabularEntryEditor(headers, fixed=True, aliases={label:["名称"]}); layout.addWidget(editor)
        if initial_text is not None: editor.setPlainText(initial_text)
        update_box=QCheckBox("既存も更新（未選択の場合は重複をスキップ）"); layout.addWidget(update_box)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("貼り付け内容を登録")
        parsed=[]
        def confirm():
            try:
                rows=list(csv.reader(io.StringIO(editor.toPlainText()),delimiter="\t",strict=True))
                if not any(cols and any(v.strip() for v in cols) for cols in rows):
                    raise ValueError("貼り付け欄にデータがありません。")
                first=next(i for i,cols in enumerate(rows) if any(v.strip() for v in cols))
                if rows[first] and normalize_header(rows[first][0]) in {"名称",normalize_header(label)}:
                    rows=rows[first+1:]
                if not any(cols and cols[0].strip() for cols in rows):
                    raise ValueError("登録対象がありません。")
                parsed.extend(rows)
                dlg.accept()
            except (ValueError,csv.Error) as exc:
                QMessageBox.warning(dlg,"取り込みエラー",str(exc))
        buttons.accepted.connect(confirm); buttons.rejected.connect(dlg.reject); layout.addWidget(buttons); editor.setFocus()
        if not dlg.exec() or not parsed:
            return
        update_existing=update_box.isChecked()
        added=updated=skipped=0
        duplicates=[]
        for index,cols in enumerate(parsed,start=1):
            if not cols: continue
            value=cols[0].strip()
            if not value:continue
            try:
                if len(cols)>len(headers): raise ValueError("列数を確認してください。")
                current=self.db.conn.execute("SELECT id,progress_percent,sort_order FROM choice_masters WHERE category=? AND value=?",(category,value)).fetchone()
                if current and not update_existing:
                    duplicates.append(value)
                    continue
                order=int(cols[1]) if len(cols)>1 and cols[1].strip() else index*10
                raw=cols[2].strip() if len(cols)>2 else ""
                if current and (len(cols)<2 or not cols[1].strip()): order=current[2]
                progress=None
                if category=="status":
                    if raw == "25～69（変動）" and value != "着手中":
                        raise ValueError("変動進捗は着手中専用です")
                    if raw in ("","—","－","25～69（変動）"):
                        progress=None if value=="着手中" or raw else (current[1] if current else 0)
                    else:
                        progress=int(raw)
                    if progress is not None and not 0<=progress<=100: raise ValueError("進捗率が範囲外です")
                self.db.save_choice_master(category,value,order,progress,item_id=current[0] if current else None)
                if current:updated+=1
                else:added+=1
            except (sqlite3.IntegrityError,ValueError):skipped+=1
        QMessageBox.information(self,"貼り付け結果",f"追加 {added}件、更新 {updated}件、重複スキップ {len(duplicates)}件、不正 {skipped}件。"+("\n"+"\n".join(duplicates[:20]) if duplicates else "")); self.on_change()


class BasicMastersWidget(QWidget):
    def __init__(self, db, on_change):
        super().__init__()
        root = QVBoxLayout(self)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs)
        self.item_masters = ItemMastersWidget(db, on_change)
        self.common_masters = CommonMastersWidget(db, on_change)
        self.working_calendar = WorkingCalendarWidget(db)
        self.tabs.addTab(self.item_masters, "品目マスタ")
        self.tabs.addTab(self.common_masters, "共通マスタ編集")
        self.tabs.addTab(self.working_calendar, "稼働日カレンダー")

    def refresh(self):
        self.item_masters.refresh()
        self.common_masters.refresh()
        self.working_calendar.refresh()


class MastersWidget(QWidget):
    def __init__(self,db,on_change):
        super().__init__(); self.db=db; self.on_change=on_change; self.current_master_id=None
        root=QVBoxLayout(self)
        title_bar=QHBoxLayout(); title=QLabel("工程マスタ"); title.setStyleSheet("font-size: 18px; font-weight: bold;"); title_bar.addWidget(title); title_bar.addStretch(); bulk_btn=_mes_action_button(QPushButton("一括アーカイブ／クリア／復帰"), "danger"); title_bar.addWidget(bulk_btn); root.addLayout(title_bar)
        bulk_btn.clicked.connect(lambda: open_data_management(self, self.db, self.on_change, "route_masters"))
        self.tabs=QTabWidget(); root.addWidget(self.tabs)
        route=QWidget(); layout=QVBoxLayout(route)
        bar=QHBoxLayout(); addm=QPushButton("品番工程マスタ追加"); editm=QPushButton("名称編集"); delm=QPushButton("削除"); imp=QPushButton("CSV / Excel取り込み"); paste=QPushButton("Excel貼り付け"); adds=QPushButton("工程追加"); edits=QPushButton("工程編集"); dels=QPushButton("工程削除")
        for button, kind in ((addm, "primary"), (editm, "normal"),
                             (delm, "danger"), (imp, "primary"), (paste, "normal"),
                             (adds, "primary"), (edits, "normal"), (dels, "danger")):
            _mes_action_button(button, kind)
        layout.addWidget(_mes_action_heading("工程マスタの操作"), 0)
        filter_bar = QHBoxLayout(); filter_bar.addWidget(QLabel("品目検索"))
        self.route_filter = QLineEdit(); self.route_filter.setPlaceholderText("品番・品名・材質の一部を入力")
        filter_bar.addWidget(self.route_filter); filter_clear = QPushButton("条件クリア"); filter_bar.addWidget(filter_clear)
        layout.addLayout(filter_bar)
        for w in (addm,editm,delm,imp,paste): bar.addWidget(w)
        bar.addStretch()
        for w in (adds,edits,dels): bar.addWidget(w)
        layout.addLayout(bar)
        split=QSplitter(Qt.Horizontal)
        self.master_table=QTableWidget(0,6); self.master_table.setHorizontalHeaderLabels(["品番","品名","材質","工程マスタ名","工程数","マスタ備考"]); self.master_table.setSelectionBehavior(QTableWidget.SelectRows); self.master_table.setSelectionMode(QTableWidget.SingleSelection); self.master_table.horizontalHeader().setStretchLastSection(True)
        self.step_table=QTableWidget(0,6); self.step_table.setHorizontalHeaderLabels(["工程順","手配区分","加工内容","標準発注先・作業区","標準LT（日）","工程備考"]); self.step_table.setSelectionBehavior(QTableWidget.SelectRows); self.step_table.setSelectionMode(QTableWidget.SingleSelection); self.step_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents); self.step_table.horizontalHeader().setStretchLastSection(True)
        split.addWidget(self.master_table); split.addWidget(self.step_table); split.setStretchFactor(0,2); split.setStretchFactor(1,4); layout.addWidget(split, 1)
        self.tabs.addTab(route,"加工工程マスタ")
        self.assembly_masters = AssemblyMastersWidget(self.db, self.on_change)
        self.tabs.addTab(self.assembly_masters, "組立工程マスタ")
        self.master_table.itemSelectionChanged.connect(self.select_master); addm.clicked.connect(self.add_master); editm.clicked.connect(self.edit_master); delm.clicked.connect(self.delete_master); imp.clicked.connect(self.import_master); paste.clicked.connect(self.paste_master); adds.clicked.connect(self.add_step); edits.clicked.connect(self.edit_step); dels.clicked.connect(self.delete_step); self.step_table.doubleClicked.connect(self.edit_step)

        self.route_filter.textChanged.connect(self.refresh_route_masters)
        filter_clear.clicked.connect(self.route_filter.clear)

    def selected_master_id(self):
        items=self.master_table.selectedItems(); return items[0].data(Qt.UserRole) if items else None
    def selected_step_id(self):
        items=self.step_table.selectedItems(); return items[0].data(Qt.UserRole) if items else None
    def refresh_route_masters(self, *_):
        previous=self.current_master_id
        term=self.route_filter.text().strip().casefold()
        rows=[r for r in self.db.list_route_masters() if any(term in str(v or "").casefold() for v in (r["part_no"],r["item_name"],r["item_material"]))]
        self.master_table.blockSignals(True); self.master_table.clearSelection(); self.master_table.setRowCount(len(rows)); selected=-1
        for i,r in enumerate(rows):
            vals=[r["part_no"],r["item_name"] or "（品目未登録）",r["item_material"] or "",r["route_name"],r["step_count"],r["notes"]]
            for c,v in enumerate(vals):
                it=QTableWidgetItem(str(v));
                if c==0: it.setData(Qt.UserRole,r["id"])
                self.master_table.setItem(i,c,it)
            if r["id"]==previous:selected=i
        if selected>=0:self.master_table.selectRow(selected)
        elif rows:self.master_table.selectRow(0)
        self.master_table.blockSignals(False)
        self.select_master()
    def refresh(self):
        self.refresh_route_masters()
        self.assembly_masters.refresh()
    def select_master(self): self.current_master_id=self.selected_master_id(); self.load_steps()
    def load_steps(self):
        rows=self.db.list_route_steps(self.current_master_id) if self.current_master_id else []; self.step_table.setRowCount(len(rows))
        for i,r in enumerate(rows):
            vals=[r["process_order"],r["procurement_type"],display_processing_content(r["procurement_type"],r["processing_details"]),r["vendor"],r["lead_time_days"],r["notes"]]
            for c,v in enumerate(vals):
                it=QTableWidgetItem(str(v));
                if c==0:it.setData(Qt.UserRole,r["id"])
                self.step_table.setItem(i,c,it)
    def master_input(self,row=None):
        items = list_items(self.db.conn)
        if not items and row is None:
            QMessageBox.information(self,"加工工程マスタ","先に品目マスタを登録してください。"); return None
        dlg=QDialog(self); dlg.setWindowTitle("加工工程マスタ")
        form=QFormLayout(dlg)
        part=QComboBox()
        part.setEditable(True); part.setInsertPolicy(QComboBox.NoInsert)
        for no,name,material in items:
            part.addItem(f"{no} / {name}",no)
        if row:
            index=part.findData(row["part_no"])
            if index<0:
                part.addItem(f'{row["part_no"]} / （品目未登録）',row["part_no"]);index=part.count()-1
            part.setCurrentIndex(index)
        name=QLineEdit(row["route_name"] if row else "標準工程")
        form.addRow("品目（登録済み品番から選択）",part);form.addRow("工程マスタ名",name)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
        buttons.accepted.connect(dlg.accept);buttons.rejected.connect(dlg.reject);form.addRow(buttons)
        if not dlg.exec():return None
        # Editable search text must match an actual selected item, not arbitrary text.
        index=part.findText(part.currentText())
        if index<0:
            QMessageBox.warning(self,"品目選択","登録済み品目を選択してください。");return None
        return part.itemData(index),name.text().strip() or "標準工程",row["notes"] if row else ""
    def add_master(self):
        data=self.master_input()
        if not data:return
        try:self.current_master_id=self.db.save_route_master(*data)
        except (sqlite3.IntegrityError,ValueError) as exc:QMessageBox.warning(self,"登録エラー",str(exc));return
        self.on_change()
    def edit_master(self):
        mid=self.selected_master_id(); row=self.db.get_route_master(mid) if mid else None
        if not row:return
        data=self.master_input(row)
        if not data:return
        try:self.db.save_route_master(*data,master_id=mid)
        except (sqlite3.IntegrityError,ValueError) as exc:QMessageBox.warning(self,"更新エラー",str(exc));return
        self.on_change()
    def delete_master(self):
        mid=self.selected_master_id()
        if mid and QMessageBox.question(self,"削除確認","選択した工程マスタと全工程を削除しますか？")==QMessageBox.Yes:self.db.delete_route_master(mid);self.current_master_id=None;self.on_change()
    def add_step(self):
        if not self.current_master_id:QMessageBox.information(self,"工程追加","先に品番工程マスタを選択してください。");return
        dlg=RouteMasterStepDialog(self.db,self.current_master_id,parent=self)
        if dlg.exec():
            try:self.db.save_route_step(dlg.data())
            except sqlite3.IntegrityError:QMessageBox.warning(self,"登録エラー","同じ工程順が登録されています。");return
            self.on_change()
    def edit_step(self,*_):
        sid=self.selected_step_id()
        if not sid:return
        row=self.db.conn.execute("SELECT * FROM route_master_steps WHERE id=?",(sid,)).fetchone(); dlg=RouteMasterStepDialog(self.db,self.current_master_id,row,self)
        if dlg.exec():
            try:self.db.save_route_step(dlg.data(),sid)
            except sqlite3.IntegrityError:QMessageBox.warning(self,"更新エラー","同じ工程順が登録されています。");return
            self.on_change()
    def delete_step(self):
        sid=self.selected_step_id()
        if sid and QMessageBox.question(self,"削除確認","選択したマスタ工程を削除しますか？")==QMessageBox.Yes:self.db.delete_route_step(sid);self.on_change()
    def import_master(self):
        path,_=QFileDialog.getOpenFileName(self,"工程マスタファイルを選択",str(APP_DIR),"表形式ファイル (*.csv *.xls *.xlsx)")
        if not path:return
        try:data=read_tabular_file(path,ROUTE_MASTER_HEADER_ALIASES,("加工工程マスタ","品番工程マスタ"))
        except Exception as exc:QMessageBox.critical(self,"読込エラー",str(exc));return
        self._import_route_data(data)

    def paste_master(self):
        dlg=QDialog(self)
        dlg.setWindowTitle("加工工程マスタ：Excel貼り付け")
        dlg.resize(1100,620)
        layout=QVBoxLayout(dlg)
        hint=QLabel("見出し付き貼り付けまたは直接入力ができます。必須：品番・工程順。品名・材質・工程数は参照項目（取り込み対象外）です。新規工程マスタは品目マスタへの登録が必要です。")
        hint.setWordWrap(True); layout.addWidget(hint)
        editor=TabularEntryEditor(("品番","工程マスタ名","工程順","手配区分","加工内容","標準発注先・作業区","標準LT（日）","工程備考","マスタ備考"))
        layout.addWidget(editor)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("列対応へ")
        parsed=[]
        def confirm():
            try:
                data=read_master_clipboard(editor.toPlainText())
            except Exception as exc:
                QMessageBox.warning(dlg,"取り込みエラー",str(exc))
                return
            parsed.append(data)
            dlg.accept()
        buttons.accepted.connect(confirm)
        buttons.rejected.connect(dlg.reject)
        layout.addWidget(buttons)
        editor.setFocus()
        if dlg.exec() and parsed:
            try:
                self._import_route_data(parsed[0])
            except Exception as exc:
                QMessageBox.warning(self,"取り込みエラー",str(exc))

    def _import_route_data(self, data):
        labels={"part_no":"品番","route_name":"工程マスタ名","process_order":"工程順","procurement_type":"手配区分","processing_details":"加工内容","vendor":"標準発注先・作業区","lead_time_days":"標準LT（日）","notes":"工程備考","master_notes":"マスタ備考"}
        dlg=ImportDialog(data,labels,ROUTE_MASTER_HEADER_ALIASES,{"part_no","process_order"},"加工工程マスタ 列対応",self,master_update_option=True)
        if not dlg.exec():return
        from processing_master import route_processing_candidates
        rows=dlg.mapped_rows()
        skip_existing=not dlg.update_existing.isChecked()
        missing=route_processing_candidates(self.db.conn,rows,skip_existing=skip_existing)
        approved=set()
        if missing:
            review=QDialog(self); review.setWindowTitle("未登録の加工内容マスタ"); review.resize(600,460)
            layout=QVBoxLayout(review)
            hint=QLabel(f"{len(missing)}種類の加工内容が未登録です。\n「マスタに登録して続行」で一覧の名称を承認します。\n登録しない場合は未登録名称の工程のみスキップします。")
            hint.setWordWrap(True); layout.addWidget(hint)
            preview=QTextEdit(); preview.setReadOnly(True); preview.setPlainText("\n".join(missing)); layout.addWidget(preview)
            buttons=QDialogButtonBox(QDialogButtonBox.Cancel)
            register=buttons.addButton("マスタに登録して続行",QDialogButtonBox.AcceptRole)
            skip=buttons.addButton("未登録工程をスキップして続行",QDialogButtonBox.ActionRole)
            register.clicked.connect(lambda: (approved.update(missing),review.accept()))
            skip.clicked.connect(review.accept); buttons.rejected.connect(review.reject); layout.addWidget(buttons)
            buttons.button(QDialogButtonBox.Cancel).setDefault(True)
            if not review.exec():return
        skipped=[]
        try:
            count,errors=self.db.upsert_route_master_rows(rows,data.source_file,skip_existing=skip_existing,skipped=skipped,approved_processing=approved)
        except (ValueError,sqlite3.Error) as exc:
            QMessageBox.warning(self,"取り込みエラー",str(exc));return
        msg=f"{count}工程を取り込みました。重複スキップ {len(skipped)}件。"+("\n"+"\n".join(skipped[:20]) if skipped else "")+(f"\n\n警告: {len(errors)}件\n"+"\n".join(errors[:12]) if errors else "");QMessageBox.information(self,"取り込み結果",msg);self.on_change()



# UIテーマ。処理・DBには影響させず、QtのPaletteとスタイルシートで切り替える。
# QActionからの変更と次回起動時の復元にはQSettingsを利用する。
THEME_ORGANIZATION = "YAMA AYATO"
THEME_APPLICATION = "production_manager"


def _mes_action_button(button, kind="normal"):
    """役割だけを付与する。配色はアプリ全体のテーマ側で一元管理する。"""
    button.setMinimumHeight(34)
    button.setProperty("mesKind", kind)
    return button


def _mes_action_heading(title):
    label = QLabel(title)
    label.setProperty("mesHeading", True)
    return label


def _mes_theme_stylesheet(dark: bool) -> str:
    """Fusionの標準部品と、MES固有の操作ボタンを同じテーマで描画する。"""
    if dark:
        bg, surface, elevated, fg, muted, border = (
            "#171c25", "#222b38", "#2d3949", "#e8eef8", "#b5c3d6", "#425269"
        )
        tab, selected, hover, input_bg = "#273344", "#335b84", "#33465e", "#1c2532"
        primary, primary_hover, primary_border = "#3078bc", "#438ed1", "#62a0da"
        normal_bg, normal_fg, normal_border = "#30445e", "#e0eeff", "#55769a"
        danger_bg, danger_fg, danger_border = "#613943", "#ffdddd", "#b66b78"
        heading_bg, heading_fg, heading_border = "#293b52", "#d7e9ff", "#63a1dc"
        highlight_text = "#ffffff"
    else:
        bg, surface, elevated, fg, muted, border = (
            "#f3f6fb", "#ffffff", "#f0f5fa", "#243246", "#586b82", "#c4d1de"
        )
        tab, selected, hover, input_bg = "#edf3f9", "#c6dff6", "#e1ecf7", "#ffffff"
        primary, primary_hover, primary_border = "#175a9d", "#286db1", "#114578"
        normal_bg, normal_fg, normal_border = "#e8f1fb", "#153b63", "#acc7e5"
        danger_bg, danger_fg, danger_border = "#fff1f0", "#9d2822", "#dfaaa6"
        heading_bg, heading_fg, heading_border = "#eef5fc", "#174b7a", "#387db7"
        highlight_text = "#ffffff"
    # アプリの配置先を基準に矢印画像を参照（起動時の作業ディレクトリに依存しない）。
    arrow_dir = (APP_DIR / "ui_assets").as_posix()
    arrow_theme = "dark" if dark else "light"
    # 色コードは固定の開発テーマ値。ユーザー入力をスタイルシートに埋め込まない。
    return f"""
    QMainWindow, QDialog {{ background-color: {bg}; color: {fg}; }}
    QWidget {{ color: {fg}; }}
    QTabWidget::pane {{ border: 1px solid {border}; background: {surface}; }}
    QTabBar::tab {{ background: {tab}; color: {fg}; border: 1px solid {border};
                    padding: 8px 15px; min-width: 54px; }}
    QTabBar::tab:selected {{ background: {selected}; font-weight: bold; }}
    QTabBar::tab:hover {{ background: {hover}; }}
    QGroupBox {{ border: 1px solid {border}; border-radius: 5px;
                 margin-top: 9px; padding-top: 8px; font-weight: 600; }}
    QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; }}
    QTableWidget, QTreeWidget, QTableView, QTreeView, QListView {{
        background-color: {surface}; alternate-background-color: {elevated};
        color: {fg}; gridline-color: {border}; border: 1px solid {border};
        selection-background-color: {selected}; selection-color: {fg};
    }}
    QHeaderView::section {{ background: {elevated}; color: {fg};
                            border: 1px solid {border}; padding: 5px; }}
    QLineEdit, QSpinBox, QDateEdit, QComboBox, QTextEdit {{
        background-color: {input_bg}; color: {fg}; border: 1px solid {border};
        border-radius: 4px; padding: 4px;
    }}
    QSpinBox {{ padding-right: 24px; min-height: 28px; }}
    QSpinBox::up-button, QSpinBox::down-button {{
        subcontrol-origin: border; width: 22px;
        background: {elevated}; border-left: 1px solid {border};
    }}
    QSpinBox::up-button {{ subcontrol-position: top right; border-top-right-radius: 4px;
                           border-bottom: 1px solid {border}; }}
    QSpinBox::down-button {{ subcontrol-position: bottom right; border-bottom-right-radius: 4px; }}
    QSpinBox::up-button:hover, QSpinBox::down-button:hover {{ background: {hover}; }}
    QSpinBox::up-button:pressed, QSpinBox::down-button:pressed {{ background: {selected}; }}
    QSpinBox::up-arrow {{ image: url("{arrow_dir}/{arrow_theme}_up.png"); width: 10px; height: 7px; }}
    QSpinBox::down-arrow {{ image: url("{arrow_dir}/{arrow_theme}_down.png"); width: 10px; height: 7px; }}
    QSpinBox::up-arrow:disabled, QSpinBox::up-arrow:off {{ image: url("{arrow_dir}/{arrow_theme}_up_disabled.png"); }}
    QSpinBox::down-arrow:disabled, QSpinBox::down-arrow:off {{ image: url("{arrow_dir}/{arrow_theme}_down_disabled.png"); }}
    QComboBox QAbstractItemView {{ background: {surface}; color: {fg};
                                  selection-background-color: {selected}; }}
    QPushButton {{ background: {elevated}; color: {fg}; border: 1px solid {border};
                   border-radius: 5px; padding: 6px 12px; min-height: 21px; }}
    QPushButton:hover {{ background: {hover}; }}
    QPushButton:disabled {{ color: {muted}; border-color: {border}; }}
    QPushButton[mesKind="primary"] {{ background: {primary}; color: {highlight_text};
                                      border: 1px solid {primary_border}; font-weight: 600; }}
    QPushButton[mesKind="primary"]:hover {{ background: {primary_hover}; }}
    QPushButton[mesKind="normal"] {{ background: {normal_bg}; color: {normal_fg};
                                     border: 1px solid {normal_border}; font-weight: 600; }}
    QPushButton[mesKind="normal"]:hover {{ background: {hover}; }}
    QPushButton[mesKind="danger"] {{ background: {danger_bg}; color: {danger_fg};
                                     border: 1px solid {danger_border}; font-weight: 600; }}
    QPushButton[mesKind="danger"]:hover {{ border: 2px solid {danger_border}; }}
    QLabel[mesHeading="true"] {{ font-weight: bold; color: {heading_fg};
                                  background: {heading_bg}; border-left: 4px solid {heading_border};
                                  padding: 5px 8px; }}
    QMenuBar, QMenu, QStatusBar {{ background: {surface}; color: {fg}; }}
    QMenu::item:selected {{ background: {selected}; }}
    QToolTip {{ color: {fg}; background: {elevated}; border: 1px solid {border}; }}
    QProgressBar {{ border: 1px solid {border}; background: {surface};
                    color: {fg}; text-align: center; border-radius: 3px; }}
    QProgressBar::chunk {{ background: {primary}; }}
    QSplitter::handle {{ background: {border}; }}
    """


def _apply_mes_theme(app: QApplication, dark: bool) -> None:
    app.setStyle("Fusion")
    palette = QPalette()
    if dark:
        roles = {
            QPalette.Window: "#171c25", QPalette.WindowText: "#e8eef8",
            QPalette.Base: "#222b38", QPalette.AlternateBase: "#2d3949",
            QPalette.ToolTipBase: "#2d3949", QPalette.ToolTipText: "#e8eef8",
            QPalette.Text: "#e8eef8", QPalette.Button: "#30445e",
            QPalette.ButtonText: "#e8eef8", QPalette.Highlight: "#335b84",
            QPalette.HighlightedText: "#ffffff", QPalette.PlaceholderText: "#9cacc0",
            QPalette.Link: "#75b7f0", QPalette.BrightText: "#eab48f",
        }
    else:
        roles = {
            QPalette.Window: "#f3f6fb", QPalette.WindowText: "#243246",
            QPalette.Base: "#ffffff", QPalette.AlternateBase: "#f0f5fa",
            QPalette.ToolTipBase: "#ffffff", QPalette.ToolTipText: "#243246",
            QPalette.Text: "#243246", QPalette.Button: "#e8f1fb",
            QPalette.ButtonText: "#243246", QPalette.Highlight: "#c6dff6",
            QPalette.HighlightedText: "#243246", QPalette.PlaceholderText: "#67798c",
            QPalette.Link: "#175a9d", QPalette.BrightText: "#984b30",
        }
    for role, color in roles.items():
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    app.setStyleSheet(_mes_theme_stylesheet(dark))


class WorkOrdersWidget(QWidget):
    """製番独立の製作指示と専用の工程状態を管理。旧part_id工程は別管理。"""
    def __init__(self, db, on_change):
        super().__init__()
        self.db = db
        self.on_change = on_change
        layout = QVBoxLayout(self)
        explanation = QLabel(
            "手配連携または独立した製作指示と工程実績を管理します。"
            "個別手配連携済みの工程構成・予定日は手配を参照します。工程ごとの数量実績と物流状態を管理し、"
            "まとめ手配の引当・出庫は組立実績で管理します。")
        explanation.setWordWrap(True)
        explanation.setStyleSheet("font-size:11px; padding:3px 2px;")
        layout.addWidget(explanation)
        layout.addWidget(_mes_action_heading("製作指示の操作"))
        actions = QHBoxLayout()
        add_button = _mes_action_button(QPushButton("＋ 製作指示を登録"), "primary")
        add_button.clicked.connect(self.add_order)
        reload_button = _mes_action_button(QPushButton("一覧を更新"))
        reload_button.clicked.connect(self.refresh)
        self.route_button = _mes_action_button(QPushButton("独立指示：工程マスタから展開…"), "primary")
        self.route_button.clicked.connect(self.expand_selected_route)
        self.route_button.hide()
        actions.addWidget(add_button)
        edit_order_btn = _mes_action_button(QPushButton("製作指示を編集"))
        edit_order_btn.clicked.connect(self.edit_order)
        delete_order_btn = _mes_action_button(QPushButton("製作指示を削除"), "danger")
        delete_order_btn.clicked.connect(self.delete_order)
        actions.addWidget(edit_order_btn); actions.addWidget(delete_order_btn)
        actions.addWidget(self.route_button)
        actions.addWidget(reload_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        search_layout = QHBoxLayout()
        self.order_search = QLineEdit()
        self.order_search.setPlaceholderText("製作指示番号・指示元製番・品番・品名（空白区切りでAND検索）")
        self.order_search.setClearButtonEnabled(True)
        search_layout.addWidget(self.order_search, 1)
        search_button = QPushButton("検索")
        search_button.clicked.connect(self.refresh)
        search_layout.addWidget(search_button)
        clear_button = QPushButton("解除")
        clear_button.clicked.connect(self.clear_order_search)
        search_layout.addWidget(clear_button)
        self.order_search_count = QLabel()
        search_layout.addWidget(self.order_search_count)
        layout.addLayout(search_layout)
        self.order_search.returnPressed.connect(self.refresh)
        self.order_search.textChanged.connect(self.refresh)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ["製作指示番号", "指示元製番", "品番", "品名", "指示数量", "必要日", "工程ルートID", "備考"])
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self.refresh_operations)
        layout.addWidget(self.table, 1)
        layout.addWidget(QLabel("工程別実績一覧（処理・良品・不良はそれぞれ累計数量）"))
        self.operation_table = QTableWidget(0, 15)
        self.operation_table.setHorizontalHeaderLabels(
            ["工程順", "作業内容", "担当区分", "担当部署／発注先", "工程状態",
             "着手可否", "完了日", "着手予定日", "完成予定日", "処理累計", "良品累計", "不良累計", "次工程引渡累計", "連携区分", "工程進捗"])
        self.operation_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.operation_table.setSelectionMode(QTableWidget.SingleSelection)
        self.operation_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.operation_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.operation_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.operation_table, 1)
        layout.addWidget(_mes_action_heading("選択した工程の操作"))
        step_actions = QHBoxLayout()
        add_step_btn = _mes_action_button(QPushButton("＋ 選択した製作指示に工程を登録"), "primary")
        add_step_btn.clicked.connect(self.add_operation)
        change_state_btn = _mes_action_button(QPushButton("工程状態を変更"))
        change_state_btn.clicked.connect(self.change_operation_state)
        step_actions.addWidget(add_step_btn)
        step_actions.addWidget(change_state_btn)
        # 第12段階: 工程一覧には重要な累計だけを表示し、操作は工程別ダイアログへ集約。
        detail_btn = _mes_action_button(QPushButton("選択工程の実績管理…"), "primary")
        detail_btn.clicked.connect(self.open_operation_details)
        step_actions.addWidget(detail_btn)
        step_actions.addStretch(1)
        layout.addLayout(step_actions)

        self.operation_detail_dialog = QDialog(self)
        self.operation_detail_dialog.setWindowTitle("工程実績管理")
        self.operation_detail_dialog.resize(850, 560)
        detail_layout = QVBoxLayout(self.operation_detail_dialog)
        self.detail_operation_label = QLabel("工程を選択してください")
        detail_layout.addWidget(self.detail_operation_label)
        self.quantity_summary = QLabel("工程を選択してください")
        self.quantity_summary.setWordWrap(True)
        detail_layout.addWidget(self.quantity_summary)
        self.detail_tabs = QTabWidget(self.operation_detail_dialog)
        detail_layout.addWidget(self.detail_tabs, 1)

        quantity_page = QWidget()
        quantity_layout = QVBoxLayout(quantity_page)
        quantity_layout.addWidget(QLabel("数量実績（実績日・処理数・良品数・不良数）"))
        self.quantity_table = QTableWidget(0, 4)
        self.quantity_table.setHorizontalHeaderLabels(["実績日", "処理数", "良品数", "不良数"])
        self.quantity_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.quantity_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.quantity_table.setSelectionMode(QTableWidget.SingleSelection)
        self.quantity_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        quantity_layout.addWidget(self.quantity_table, 1)
        quantity_actions = QHBoxLayout()
        for title, callback in (
            ("数量実績を登録", self.add_quantity_record),
            ("選択実績を修正", self.edit_quantity_record),
            ("選択実績を削除", self.delete_quantity_record),
        ):
            button = _mes_action_button(QPushButton(title),
                "danger" if "削除" in title else "primary" if "登録" in title else "normal")
            button.clicked.connect(callback)
            quantity_actions.addWidget(button)
        quantity_layout.addLayout(quantity_actions)
        self.detail_tabs.addTab(quantity_page, "数量実績")

        handoff_page = QWidget()
        handoff_layout = QVBoxLayout(handoff_page)
        handoff_layout.addWidget(QLabel("工程間引渡実績（製作指示の最終納品とは別）"))
        self.handoff_table = QTableWidget(0, 2)
        self.handoff_table.setHorizontalHeaderLabels(["引渡日", "引渡数量"])
        self.handoff_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.handoff_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.handoff_table.setSelectionMode(QTableWidget.SingleSelection)
        self.handoff_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        handoff_layout.addWidget(self.handoff_table, 1)
        handoff_actions = QHBoxLayout()
        for title, callback in (
            ("次工程へ引渡を登録", self.add_handoff_record),
            ("選択引渡を修正", self.edit_handoff_record),
            ("選択引渡を削除", self.delete_handoff_record),
        ):
            button = _mes_action_button(QPushButton(title),
                "danger" if "削除" in title else "primary" if "登録" in title else "normal")
            button.clicked.connect(callback)
            handoff_actions.addWidget(button)
        handoff_layout.addLayout(handoff_actions)
        self.detail_tabs.addTab(handoff_page, "工程間引渡")
        dialog_actions = QDialogButtonBox(QDialogButtonBox.Close)
        dialog_actions.rejected.connect(self.operation_detail_dialog.reject)
        detail_layout.addWidget(dialog_actions)
        layout.addWidget(_mes_action_heading("製作指示の納品・引渡"))
        delivery_note = QLabel("製作指示の成果物を引き渡す実績です（社外加工先からの受入とは別）")
        delivery_note.setStyleSheet("font-size:11px;")
        layout.addWidget(delivery_note)
        self.delivery_summary_label = QLabel("製作指示を選択してください")
        layout.addWidget(self.delivery_summary_label)
        self.logistics_summary_label = QLabel("物流状態：－")
        self.logistics_summary_label.setWordWrap(True)
        layout.addWidget(self.logistics_summary_label)
        logistics_btn = _mes_action_button(QPushButton("納入・検査／検品・入庫・出庫状態を変更…"), "primary")
        logistics_btn.clicked.connect(self.change_logistics_stage)
        layout.addWidget(logistics_btn, 0, Qt.AlignLeft)
        delivery_actions = QHBoxLayout()
        add_delivery_btn = _mes_action_button(QPushButton("＋ 納品実績を登録"), "primary")
        add_delivery_btn.clicked.connect(self.add_delivery_record)
        delivery_actions.addWidget(add_delivery_btn)
        edit_delivery_btn = _mes_action_button(QPushButton("選択した納品実績を修正"))
        edit_delivery_btn.clicked.connect(self.edit_delivery_record)
        delivery_actions.addWidget(edit_delivery_btn)
        delete_delivery_btn = _mes_action_button(QPushButton("選択した納品実績を削除"), "danger")
        delete_delivery_btn.clicked.connect(self.delete_delivery_record)
        delivery_actions.addWidget(delete_delivery_btn)
        delivery_actions.addStretch(1)
        layout.addLayout(delivery_actions)
        self.delivery_table = QTableWidget(0, 2)
        self.delivery_table.setHorizontalHeaderLabels(["納品日", "納品数量"])
        self.delivery_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.delivery_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.delivery_table.setSelectionMode(QTableWidget.SingleSelection)
        self.delivery_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self.delivery_table, 1)
        self.operation_table.itemSelectionChanged.connect(self.refresh_quantities)
        self.refresh()

    def open_operation_details(self):
        """選択工程に紐づく数量・引渡の実績操作を、専用画面で完結させる。"""
        step_id = self.selected_operation_id()
        if step_id is None:
            QMessageBox.warning(self, "工程実績管理", "工程を選択してください")
            return
        current_row = self.operation_table.currentRow()
        order_row = self.table.currentRow()
        order_no = self.table.item(order_row, 0).text() if order_row >= 0 and self.table.item(order_row, 0) else ""
        step_no = self.operation_table.item(current_row, 0).text() if current_row >= 0 else ""
        step_name = self.operation_table.item(current_row, 1).text() if current_row >= 0 else ""
        self.detail_operation_label.setText(f"製作指示：{order_no}　／　工程：{step_no} {step_name}")
        self.refresh_quantities()
        self.detail_tabs.setCurrentIndex(0)
        self.operation_detail_dialog.exec()
        self.refresh_operations()

    def expand_selected_route(self):
        """手配用マスタを明示選択してMES工程へ展開（自動一括登録は行わない）。"""
        order_id = self.selected_order_id()
        if order_id is None:
            QMessageBox.warning(self, "工程展開", "製作指示を選択してください")
            return
        if self.db.conn.execute("SELECT 1 FROM mes_work_order_sources WHERE work_order_id=?", (order_id,)).fetchone():
            QMessageBox.warning(self, "工程管理", "手配連携済みの工程構成変更は未対応です。")
            return
        row = self.db.conn.execute(
            'SELECT part_no,required_date FROM mes_work_orders WHERE id=?', (order_id,)).fetchone()
        masters = list_matching_masters(self.db.conn, row[0])
        if not masters:
            QMessageBox.warning(self, "工程展開", "この品番に一致する工程マスタがありません")
            return
        labels = [f"{master[2]}（マスタID {master[0]}）" for master in masters]
        selected, ok = QInputDialog.getItem(self, "工程マスタを選択", "展開する工程マスタ", labels, 0, False)
        if not ok:
            return
        master_id = masters[labels.index(selected)][0]
        try:
            plan = preview_route(self.db.conn, order_id, master_id)
        except MesRoutePlanningError as exc:
            QMessageBox.warning(self, "工程展開できません", str(exc))
            return
        lines = [f"{r[0]}：{r[1]}／{r[2]} {r[3]}　{r[5]} ～ {r[6]}（LT {r[4]}暦日）"
                 for r in plan]
        confirmation = ("次の工程・予定日を登録しますか？\n"
                        "※簡易逆算：暦日／工程間余裕なし／設備負荷なし。"
                        "社内担当は展開後に実際の担当部署を確認してください。\n\n"
                        + "\n".join(lines))
        if QMessageBox.question(self, "工程展開の確認", confirmation,
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            expand_route(self.db.conn, order_id, master_id)
        except (MesRoutePlanningError, sqlite3.IntegrityError) as exc:
            QMessageBox.warning(self, "工程展開失敗", str(exc))
            return
        self.on_change()
        QMessageBox.information(self, "工程展開", f"{len(plan)}工程を展開しました")

    def edit_order(self):
        from work_order_management import order_snapshot, update_order, has_execution, quantity_limit
        oid=self.selected_order_id()
        if oid is None: return
        expected=order_snapshot(self.db.conn,oid)
        row=self.db.conn.execute('SELECT work_order_no,planned_quantity,required_date,notes FROM mes_work_orders WHERE id=?',(oid,)).fetchone()
        dlg=QDialog(self); dlg.setWindowTitle("製作指示を編集"); form=QFormLayout(dlg)
        number=QLineEdit(row[0]); qty=QSpinBox()
        progressed = has_execution(self.db.conn,oid)
        limit_error = False
        try:
            limit = quantity_limit(self.db.conn,oid)
            limit_text = ("独立登録：手配元未接続のため手配数量上限なし" if limit is None
                          else "手配連携済み：指示数量は固定です。必要に応じて取消・再発行してください。")
        except ValueError as exc:
            limit = row[1]; limit_error = True
            limit_text = f"手配元を確認できません：{exc}。数量変更のみ保護します。"
        qty.setRange(1, max(row[1], 999999999 if limit is None else limit))
        qty.setValue(row[1]); qty.setEnabled(not progressed and not limit_error and limit is None)
        if limit is not None and row[1] > limit and not limit_error:
            limit_text += "。現在の指示が上限を超過しています。変更時は上限以下にしてください。"
        if progressed:
            limit_text += "。進行・実績があるため数量変更のみ暫定保護。番号・必要日・備考は編集できます。"
        guidance=QLabel(limit_text); guidance.setWordWrap(True); form.addRow(guidance)
        required=QLineEdit(row[2] or ''); notes=QLineEdit(row[3] or '')
        for label,widget in [("製作指示番号",number),("指示数量",qty),("必要日（YYYY-MM-DD）",required),("備考",notes)]: form.addRow(label,widget)
        buttons=QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel); form.addRow(buttons); buttons.rejected.connect(dlg.reject)
        def submit():
            try: update_order(self.db.conn,oid,expected,number.text(),qty.value(),required.text(),notes.text())
            except (ValueError,sqlite3.Error) as exc: QMessageBox.warning(dlg,"編集できません",str(exc)); return
            dlg.accept(); self.on_change()
        buttons.accepted.connect(submit); dlg.exec()

    def delete_order(self):
        from work_order_management import order_snapshot, delete_order
        oid=self.selected_order_id()
        if oid is None: return
        expected=order_snapshot(self.db.conn,oid)
        number=self.db.conn.execute('SELECT work_order_no FROM mes_work_orders WHERE id=?',(oid,)).fetchone()[0]
        mode = getattr(self.window(), "admin_mode", None)
        if mode is not None and mode.enabled:
            from admin_work_order import deletion_snapshot, admin_delete_order
            try:
                preview = deletion_snapshot(self.db.conn, oid)
                lines = [f"{label}：{len(rows)}件" for label, _, _, rows in preview]
                message = (f"{number} を関連実績・訂正履歴を含めて完全削除します。\n"
                           "元の手配は維持され、指示数量は未指示へ戻ります。\n"
                           "この操作は取り消せません。事前にDBをバックアップしてください。\n\n"
                           + "\n".join(lines) + "\n\n削除しますか？")
                if QMessageBox.warning(self, "管理者：製作指示の完全削除", message,
                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                    return
                admin_delete_order(self.db.conn, oid, preview, mode=mode, confirmed=True)
            except (ValueError, sqlite3.Error) as exc:
                QMessageBox.warning(self, "削除できません", str(exc)); return
            self.on_change(); return
        if QMessageBox.question(self,"製作指示削除",f"{number} とその指示工程を削除しますか？ 元の手配は維持されます。",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes: return
        try: delete_order(self.db.conn,oid,expected)
        except (ValueError,sqlite3.Error) as exc: QMessageBox.warning(self,"削除できません",str(exc)); return
        self.on_change()

    def selected_order_id(self):
        items = self.table.selectedItems()
        return items[0].data(Qt.UserRole) if items else None

    def selected_operation_id(self):
        items = self.operation_table.selectedItems()
        return items[0].data(Qt.UserRole) if items else None

    def add_order(self):
        order_no, ok = QInputDialog.getText(self, "製作指示登録", "製作指示番号（例：M-001）")
        if not ok: return
        part_no, ok = QInputDialog.getText(self, "製作指示登録", "品番")
        if not ok: return
        quantity, ok = QInputDialog.getInt(self, "製作指示登録", "指示数量", 1, 1, 999999999, 1)
        if not ok: return
        required_date, ok = QInputDialog.getText(self, "製作指示登録", "必要日（YYYY-MM-DD、省略可）")
        if not ok: return
        route_code, ok = QInputDialog.getText(self, "製作指示登録", "工程ルートID（省略可）")
        if not ok: return
        try:
            register_work_order(self.db.conn, order_no, part_no, quantity, required_date, route_code)
        except WorkOrderError as exc:
            QMessageBox.warning(self, "製作指示登録", str(exc))
            return
        self.on_change()
        QMessageBox.information(self, "製作指示登録", "製作指示を登録しました")

    def refresh(self):
        selected = self.selected_order_id()
        all_rows = list_work_orders(self.db.conn)
        source_labels = source_production_labels(self.db.conn)
        part_names = source_part_names(self.db.conn)
        rows = filter_work_orders(all_rows, source_labels, part_names, self.order_search.text())
        self.order_search_count.setText(f"{len(rows)} / {len(all_rows)}件")
        self.table.blockSignals(True)
        self.table.clearSelection()
        self.table.setRowCount(len(rows))
        selected_row = None
        for i, row in enumerate(rows):
            for j, value in enumerate((row[1], source_labels[row[0]], row[2], display_part_names(part_names.get(row[0], ())), row[3], row[4] or "", row[5], row[6])):
                cell = QTableWidgetItem(str(value))
                cell.setData(Qt.UserRole, row[0])
                if j in (1, 3):
                    cell.setToolTip(str(value))
                self.table.setItem(i, j, cell)
            if row[0] == selected:
                selected_row = i
        if selected_row is not None:
            self.table.selectRow(selected_row)
        elif rows and selected is None and not self.order_search.text().strip():
            self.table.selectRow(0)
        self.table.blockSignals(False)
        self.refresh_operations()

    def clear_order_search(self):
        self.order_search.clear()
        self.refresh()

    def refresh_operations(self):
        order_id = self.selected_order_id()
        self.route_button.setVisible(can_expand_independent_route(self.db.conn, order_id))
        previous_step_id = self.selected_operation_id()
        self.operation_table.blockSignals(True)
        self.operation_table.setRowCount(0)
        self.quantity_table.setRowCount(0)
        self.quantity_summary.setText("工程を選択してください")
        if order_id is None:
            self.operation_table.blockSignals(False)
            self.refresh_deliveries()
            return
        selected_row = None
        for i, step in enumerate(list_order_operations(self.db.conn, order_id)):
            self.operation_table.insertRow(i)
            ready = order_operation_can_start(self.db.conn, step[0])
            ready_label = ("可能" if ready else "不可") if step[6] == "未着手" else "－"
            processed, good, defective = quantity_totals(self.db.conn, step[0])
            planned = self.db.conn.execute('SELECT planned_quantity FROM mes_work_orders WHERE id=?', (order_id,)).fetchone()[0]
            visible_state = operation_display_state(self.db.conn, step[0], step[6], planned)
            from progress_inferred_completion import inference_label
            inferred_note = inference_label(self.db.conn, "completion", step[0]) if step[6] == "完了" else ""
            dates = operation_dates(self.db.conn, step[0])
            values = (str(step[2]), step[3], step[4], step[5], visible_state,
                      ready_label, step[7] or "", dates.start or "", dates.finish or "",
                      str(processed), str(good), str(defective), str(handoff_total(self.db.conn, step[0])),
                      split_label(self.db.conn, step[0]), "100%" if step[6] == "完了" else "—")
            for j, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setData(Qt.UserRole, step[0])
                if j in (7, 8):
                    cell.setToolTip(dates.tooltip())
                if 9 <= j <= 12:
                    cell.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if inferred_note and j == 6:
                    cell.setText(value + "（見なし履歴あり）")
                    cell.setToolTip(inferred_note)
                self.operation_table.setItem(i, j, cell)
            if step[0] == previous_step_id:
                selected_row = i
        if self.operation_table.rowCount() > 0:
            self.operation_table.selectRow(selected_row if selected_row is not None else 0)
        self.operation_table.blockSignals(False)
        self.refresh_quantities()
        self.refresh_deliveries()

    def refresh_quantities(self):
        step_id = self.selected_operation_id()
        self.quantity_table.setRowCount(0)
        self.handoff_table.setRowCount(0)
        if step_id is None:
            self.quantity_summary.setText("工程を選択してください")
            return
        total = quantity_totals(self.db.conn, step_id)
        remaining = available_input_quantity(self.db.conn, step_id)
        order_id = self.selected_order_id()
        conflicts = list_quantity_inconsistencies(self.db.conn, order_id) if order_id is not None else []
        warning = (f"  【過去データの工程間数量矛盾：{len(conflicts)}件。自動修正なし】"
                   if conflicts else "")
        self.quantity_summary.setText(
            f"累計：処理 {total[0]} 個／良品 {total[1]} 個／不良 {total[2]} 個"
            f"／今回追加できる処理数 {max(0, remaining)} 個"
            f"／次工程へ引渡済 {handoff_total(self.db.conn, step_id)} 個"
            f"／前工程から受領済 {received_total(self.db.conn, step_id)} 個"
            "  ※不良数は補充必要数ではありません" + warning)
        from progress_inferred_completion import inference_label
        for i, record in enumerate(list_quantity_records(self.db.conn, step_id)):
            self.quantity_table.insertRow(i)
            for j, value in enumerate(record[2:6]):
                cell = QTableWidgetItem(str(value))
                cell.setData(Qt.UserRole, record[0])
                note = inference_label(self.db.conn, "quantity", record[0])
                if note:
                    cell.setToolTip(note)
                    if j == 0: cell.setText(str(value) + "（見なし）")
                self.quantity_table.setItem(i, j, cell)
        for i, record in enumerate(list_handoffs(self.db.conn, step_id)):
            self.handoff_table.insertRow(i)
            for j, value in enumerate((record[1], str(record[2]))):
                cell = QTableWidgetItem(value)
                cell.setData(Qt.UserRole, record[0])
                note = inference_label(self.db.conn, "handoff", record[0])
                if note:
                    cell.setToolTip(note)
                    if j == 0: cell.setText(str(value) + "（見なし）")
                self.handoff_table.setItem(i, j, cell)

    def refresh_deliveries(self):
        order_id = self.selected_order_id()
        self.delivery_table.setRowCount(0)
        self.logistics_summary_label.setText("物流状態：－")
        if order_id is None:
            self.delivery_summary_label.setText("製作指示を選択してください")
            return
        summary = delivery_summary(self.db.conn, order_id)
        try:
            p = final_procurement(self.db.conn, order_id)
            state = canonical_stage(p["status"])
            if state in LOGISTICS_STAGES:
                earlier = LOGISTICS_STAGES[:LOGISTICS_STAGES.index(state)]
                text = f"物流状態：{logistics_label(state)}　手配進捗 {LOGISTICS_PERCENT[state]}%"
                if earlier: text += "　／　前段階済み（見なしを含む）：" + "・".join(map(logistics_label,earlier))
            else:
                text = "物流状態：納入前（工程・納品実績を確認）"
            self.logistics_summary_label.setText(text)
        except ProcurementConflict:
            self.logistics_summary_label.setText("物流状態：未連携")
        self.delivery_summary_label.setText(
            f"納品状態：{summary['status']}　指示 {summary['planned']} 個／"
            f"最終工程良品 {summary['final_good']} 個／納品済 {summary['delivered']} 個／"
            f"納品残 {summary['remaining']} 個　※不良実績延べ {summary['defective_events']} 個")
        for i, record in enumerate(list_deliveries(self.db.conn, order_id)):
            self.delivery_table.insertRow(i)
            for j, value in enumerate((record[1], str(record[2]))):
                item = QTableWidgetItem(value)
                item.setData(Qt.UserRole, record[0])
                self.delivery_table.setItem(i, j, item)

    def change_logistics_stage(self):
        wid = self.selected_order_id()
        if wid is None:
            return
        try:
            p = final_procurement(self.db.conn, wid)
            states = ("発注済",) + LOGISTICS_STAGES
            old = p["status"]
            current = canonical_stage(old)
            if current not in states:
                raise ProcurementConflict("旧状態・未手配は対象外です。")
            mode = getattr(self.db, "admin_mode", None)
            choices = states if getattr(mode,"enabled",False) else states[states.index(current):]
            labels = ["着手中・納入待ち" if x=="発注済" else logistics_label(x) for x in choices]
            value, ok = QInputDialog.getItem(self,"物流状態","状態（途中段階は見なし済み）",labels,choices.index(current),False)
            if not ok: return
            target = choices[labels.index(value)]
            if target == current: return
            if QMessageBox.question(self,"物流状態の確認",f"{logistics_label(old)} → {value}\n数量・日付実績は変更しません。状態を更新しますか？",QMessageBox.Yes | QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
                return
            with self.db.conn:
                self.db.conn.execute("BEGIN IMMEDIATE")
                set_stage(self.db.conn,p["id"],target,expected=old,mode=mode)
        except (ProcurementConflict, sqlite3.Error) as exc:
            QMessageBox.warning(self,"物流状態",str(exc)); return
        self.on_change()

    def add_delivery_record(self):
        order_id = self.selected_order_id()
        if order_id is None:
            QMessageBox.warning(self, "納品実績", "製作指示を選択してください")
            return
        day, ok = QInputDialog.getText(self, "納品実績", "納品日（YYYY-MM-DD）", text=date.today().isoformat())
        if not ok: return
        facts=delivery_summary(self.db.conn,order_id)
        available=max(0,min(facts["planned"],facts["final_good"])-facts["delivered"])
        if not available:
            QMessageBox.information(self,"納品実績","納品可能な良品がありません。数量実績を確認してください。"); return
        qty, ok = QInputDialog.getInt(self, "納品実績", "今回の納品数量", available, 1, available, 1)
        if not ok: return
        if QMessageBox.question(self, "納品実績の確認",
                f"{day} に {qty} 個を納品・引渡した記録を追加します。\n全工程完了かつ全良品納品時は納入済に更新します。登録しますか？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            register_delivery(self.db.conn, order_id, day, qty, close_when_complete=True)
        except WorkOrderDeliveryError as exc:
            QMessageBox.warning(self, "納品実績", str(exc))
            return
        self.on_change()

    def selected_delivery_record(self):
        order_id = self.selected_order_id()
        selected = self.delivery_table.selectedItems()
        if order_id is None or not selected:
            return None
        record_id = selected[0].data(Qt.UserRole)
        return next((r for r in list_deliveries(self.db.conn, order_id) if r[0] == record_id), None)

    def edit_delivery_record(self):
        old = self.selected_delivery_record()
        if old is None:
            QMessageBox.warning(self, "納品実績の修正", "修正する納品実績行を選択してください")
            return
        day, ok = QInputDialog.getText(self, "納品実績の修正", "納品日（YYYY-MM-DD）", text=old[1])
        if not ok: return
        qty, ok = QInputDialog.getInt(self, "納品実績の修正", "納品数量", old[2], 1, 999999999, 1)
        if not ok: return
        if QMessageBox.question(self, "納品実績の修正確認",
                f"変更前：{old[1]} {old[2]}個\n変更後：{day} {qty}個\n"
                "変更履歴を保存して修正しますか？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            changed = update_delivery(self.db.conn, old[0], day, qty)
        except (WorkOrderDeliveryError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "納品実績の修正", str(exc))
            return
        self.on_change()
        if changed:
            QMessageBox.information(self, "納品実績の修正", "修正しました。変更履歴を保存しています")

    def delete_delivery_record(self):
        old = self.selected_delivery_record()
        if old is None:
            QMessageBox.warning(self, "納品実績の削除", "削除する納品実績行を選択してください")
            return
        if QMessageBox.question(self, "納品実績の削除確認",
                f"納品日：{old[1]}\n納品数量：{old[2]}個\n\n"
                "この実績を集計対象から除外しますか？原票と削除履歴は保存します。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            delete_delivery(self.db.conn, old[0])
        except (WorkOrderDeliveryError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "納品実績の削除", str(exc))
            return
        self.on_change()
        QMessageBox.information(self, "納品実績の削除", "実績を削除しました（履歴は保存）")

    def edit_quantity_record(self):
        selected = self.quantity_table.selectedItems()
        if not selected:
            QMessageBox.warning(self, "数量実績の修正", "修正する実績行を選択してください")
            return
        record_id = selected[0].data(Qt.UserRole)
        old = next((r for r in list_quantity_records(self.db.conn, self.selected_operation_id())
                    if r[0] == record_id), None)
        if old is None:
            QMessageBox.warning(self, "数量実績の修正", "対象の実績を取得できません")
            return
        day, ok = QInputDialog.getText(self, "数量実績の修正", "実績日（YYYY-MM-DD）", text=old[2])
        if not ok: return
        processed, ok = QInputDialog.getInt(self, "数量実績の修正", "処理数量", old[3], 1, 999999999, 1)
        if not ok: return
        good, ok = QInputDialog.getInt(self, "数量実績の修正", "良品数量", min(old[4], processed), 0, processed, 1)
        if not ok: return
        defective = processed - good
        if QMessageBox.question(self, "数量実績の修正確認",
                f"変更前：{old[2]} 処理{old[3]}／良品{old[4]}／不良{old[5]}\n"
                f"変更後：{day} 処理{processed}／良品{good}／不良{defective}\n"
                "変更履歴を保存して修正しますか？") != QMessageBox.Yes:
            return
        try:
            changed = update_quantity_record(self.db.conn, record_id, day, processed, good, defective)
        except WorkOrderQuantityError as exc:
            QMessageBox.warning(self, "数量実績の修正", str(exc))
            return
        self.on_change()
        if changed:
            QMessageBox.information(self, "数量実績の修正", "実績を修正しました。訂正前の値は履歴に保存されています")

    def delete_quantity_record(self):
        selected = self.quantity_table.selectedItems()
        if not selected:
            QMessageBox.warning(self, "数量実績の削除", "削除する実績行を選択してください")
            return
        record_id = selected[0].data(Qt.UserRole)
        op_id = self.selected_operation_id()
        old = next((r for r in list_quantity_records(self.db.conn, op_id)
                    if r[0] == record_id), None)
        if old is None:
            QMessageBox.warning(self, "数量実績の削除", "対象の実績を取得できません")
            return
        confirmation = QMessageBox.question(
            self, "数量実績の削除確認",
            f"次の数量実績を削除しますか？\n"
            f"実績日：{old[2]}\n処理：{old[3]}個／良品：{old[4]}個／不良：{old[5]}個\n\n"
            "削除後は集計から除外されます。原票と削除履歴は保存されます。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if confirmation != QMessageBox.Yes:
            return
        try:
            delete_quantity_record(self.db.conn, record_id)
        except WorkOrderQuantityError as exc:
            QMessageBox.warning(self, "数量実績の削除", str(exc))
            return
        self.on_change()
        QMessageBox.information(self, "数量実績の削除", "実績を削除しました。原票と削除履歴は保存されています")

    def add_quantity_record(self):
        return self._register_quantity_for_operation(self.selected_operation_id())

    def _register_quantity_for_operation(self, step_id, *, collect_only=False, default_day=None, quantity_limit=None):
        if step_id is None:
            QMessageBox.warning(self, "数量実績", "工程を選択してください")
            return False
        dialog = QDialog(self)
        dialog.setWindowTitle("数量実績・工程間引渡の一体登録")
        form = QFormLayout(dialog)
        day_edit = QDateEdit(QDate.currentDate())
        if default_day:
            day_edit.setDate(QDate.fromString(default_day, "yyyy-MM-dd"))
        day_edit.setCalendarPopup(True)
        day_edit.setDisplayFormat("yyyy-MM-dd")
        form.addRow("実績日", day_edit)
        limit = max(0, available_input_quantity(self.db.conn, step_id) if quantity_limit is None else quantity_limit)
        if limit <= 0:
            QMessageBox.warning(self, "数量実績", "追加処理できる投入数量がありません。前工程の引渡・実績を確認してください。")
            return False
        processed_input = QSpinBox()
        processed_input.setRange(1, max(1, limit))
        good_input = QSpinBox()
        good_input.setRange(0, max(1, limit))
        processed_input.setValue(limit)
        good_input.setValue(limit)
        def adjust_good(qty):
            good_input.setMaximum(qty)
            good_input.setValue(qty)
        processed_input.valueChanged.connect(adjust_good)
        form.addRow("今回の処理数量", processed_input)
        form.addRow("今回の良品数量", good_input)
        bad_label = QLabel("0 個")
        form.addRow("今回の不良数量", bad_label)
        def update_bad():
            bad_label.setText(f"{processed_input.value()-good_input.value()} 個")
        processed_input.valueChanged.connect(update_bad)
        good_input.valueChanged.connect(update_bad)
        nxt = next_operation(self.db.conn, step_id)
        handoff_check = None
        handoff_input = None
        if nxt:
            prior_good = quantity_totals(self.db.conn, step_id)[1] - handoff_total(self.db.conn, step_id)
            handoff_check = QCheckBox("今回の登録と同時に次工程へ引き渡す")
            handoff_input = QSpinBox()
            handoff_input.setRange(0, max(0, prior_good + good_input.value()))
            handoff_input.setValue(handoff_input.maximum())
            handoff_check.setChecked(True)
            handoff_check.toggled.connect(handoff_input.setEnabled)
            def adjust_handoff(qty):
                handoff_input.setMaximum(max(0, prior_good + qty))
                handoff_input.setValue(handoff_input.maximum())
            good_input.valueChanged.connect(adjust_handoff)
            form.addRow(handoff_check)
            form.addRow("今回の引渡数量", handoff_input)
            form.addRow(QLabel("※完成と引渡は別の実績です。引渡0個の場合は引渡実績を作成しません。"))
        else:
            form.addRow(QLabel("※最終工程の成果物引渡は、納品実績から登録してください。"))
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.Accepted:
            return False
        day = day_edit.date().toString("yyyy-MM-dd")
        processed = processed_input.value()
        good = good_input.value()
        defective = processed - good
        handing = handoff_input.value() if handoff_check is not None and handoff_check.isChecked() else 0
        msg = f"処理{processed}個／良品{good}個／不良{defective}個"
        if handing:
            msg += f"\n次工程へ同時引渡：{handing}個"
        if QMessageBox.question(self, "数量実績の確認", msg + "\n登録しますか？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return False
        if collect_only:
            return (day, processed, good, defective, handing)
        try:
            register_quantity_record(self.db.conn, step_id, day, processed, good, defective, handing)
        except (WorkOrderQuantityError, WorkOrderHandoffError) as exc:
            QMessageBox.warning(self, "数量実績", str(exc))
            return False
        self.on_change()
        return True

    def selected_handoff_record(self):
        step_id = self.selected_operation_id()
        items = self.handoff_table.selectedItems()
        if step_id is None or not items:
            return None
        record_id = items[0].data(Qt.UserRole)
        return next((r for r in list_handoffs(self.db.conn, step_id) if r[0] == record_id), None)

    def edit_handoff_record(self):
        old = self.selected_handoff_record()
        if old is None:
            QMessageBox.warning(self, "工程間引渡の修正", "修正する引渡実績行を選択してください")
            return
        day, ok = QInputDialog.getText(self, "工程間引渡の修正", "引渡日（YYYY-MM-DD）", text=old[1])
        if not ok: return
        qty, ok = QInputDialog.getInt(self, "工程間引渡の修正", "引渡数量", old[2], 1, 999999999, 1)
        if not ok: return
        if QMessageBox.question(self, "工程間引渡の修正確認",
                f"変更前：{old[1]} {old[2]}個\n変更後：{day} {qty}個\n変更履歴を残して修正しますか？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            update_handoff(self.db.conn, old[0], day, qty)
        except WorkOrderHandoffError as exc:
            QMessageBox.warning(self, "工程間引渡の修正", str(exc))
            return
        self.on_change()

    def delete_handoff_record(self):
        old = self.selected_handoff_record()
        if old is None:
            QMessageBox.warning(self, "工程間引渡の削除", "削除する引渡実績行を選択してください")
            return
        if QMessageBox.question(self, "工程間引渡の削除確認",
                f"引渡日：{old[1]}\n引渡数量：{old[2]}個\n\n"
                "集計から除外しますか？原票と削除履歴は保存します。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            delete_handoff(self.db.conn, old[0])
        except WorkOrderHandoffError as exc:
            QMessageBox.warning(self, "工程間引渡の削除", str(exc))
            return
        self.on_change()

    def add_handoff_record(self):
        step_id = self.selected_operation_id()
        if step_id is None:
            QMessageBox.warning(self, "工程間引渡", "工程を選択してください")
            return
        day, ok = QInputDialog.getText(self, "工程間引渡", "引渡日（YYYY-MM-DD）", text=date.today().isoformat())
        if not ok: return
        qty, ok = QInputDialog.getInt(self, "工程間引渡", "今回の引渡数量", 1, 1, 999999999, 1)
        if not ok: return
        if QMessageBox.question(self, "工程間引渡の確認",
                f"{day} に次工程へ {qty} 個を引き渡した実績を登録します。\n"
                "最終納品とは別です。修正・削除履歴を保存します。登録しますか？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        try:
            register_handoff(self.db.conn, step_id, day, qty)
        except WorkOrderHandoffError as exc:
            QMessageBox.warning(self, "工程間引渡", str(exc))
            return
        self.on_change()

    def add_operation(self):
        order_id = self.selected_order_id()
        if order_id is None:
            QMessageBox.warning(self, "工程管理", "製作指示を選択してください")
            return
        if self.db.conn.execute("SELECT 1 FROM mes_work_order_sources WHERE work_order_id=?", (order_id,)).fetchone():
            QMessageBox.warning(self, "工程管理", "手配連携済みの工程構成変更は未対応です。")
            return
        order, ok = QInputDialog.getInt(self, "工程登録", "工程順", 10, 0, 999999, 1)
        if not ok: return
        name, ok = QInputDialog.getText(self, "工程登録", "作業内容（加工・組立）")
        if not ok: return
        kind, ok = QInputDialog.getItem(self, "担当区分", "社内／社外", list(OWNERS), 0, False)
        if not ok: return
        owner, ok = QInputDialog.getText(self, "担当", "担当部署／発注先")
        if not ok: return
        try:
            register_order_operation(self.db.conn, order_id, order, name, kind, owner)
        except WorkOrderOperationError as exc:
            QMessageBox.warning(self, "工程登録", str(exc)); return
        self.on_change()

    def change_operation_state(self):
        step_id = self.selected_operation_id()
        if step_id is None:
            QMessageBox.warning(self, "工程管理", "工程を選択してください")
            return
        state, ok = QInputDialog.getItem(self, "工程状態", "作業状態（分納は工程間引渡実績から表示）", list(STATES), 0, False)
        if not ok: return
        current = self.db.conn.execute("SELECT work_state FROM mes_work_order_operations WHERE id=?", (step_id,)).fetchone()[0]
        completed_on = None
        if state == "完了":
            completed_on, ok = QInputDialog.getText(self, "工程完了日", "実績日（YYYY-MM-DD）", text=date.today().isoformat())
            if not ok: return
            if current == "未着手":
                from progress_direct_completion import complete_unstarted_operation
                from progress_inferred_completion import completion_limit, plan_inference
                actual_limit = max(0, available_input_quantity(self.db.conn, step_id))
                inferred_limit = completion_limit(self.db.conn, step_id)
                use_inference = False
                if inferred_limit > actual_limit:
                    answer = QMessageBox.question(self, "前工程の見なし補完", f"現在の受取から処理可能：{actual_limit}個\n前工程の不足実績を見なし補完して最大{inferred_limit}個まで報告しますか？\n既存の実績は変更しません。", QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel, QMessageBox.No)
                    if answer == QMessageBox.Cancel:
                        return
                    use_inference = answer == QMessageBox.Yes
                if not use_inference and not order_operation_can_start(self.db.conn, step_id):
                    QMessageBox.warning(self, "工程完了", "前工程からの引渡実績と処理可能数量が必要です。")
                    return
                actual = self._register_quantity_for_operation(step_id, collect_only=True, default_day=completed_on, quantity_limit=inferred_limit if use_inference else None)
                if not actual:
                    return
                try:
                    plan = plan_inference(self.db.conn, step_id, actual[1], actual[0]) if use_inference else None
                    detail = ""
                    if plan:
                        detail = "\n\n前工程の見なし補完（報告日を記録・実際の日付は未確認）：\n" + "\n".join(f"工程{x.sequence} {x.name}：処理・良品 +{x.process}個／引渡 +{x.handoff}個" + ("／完了" if x.complete else "") for x in plan)
                    if QMessageBox.question(self, "工程完了確認", "着手済みとみなし、入力した数量実績と工程完了を一括登録しますか？" + detail, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                        return
                    complete_unstarted_operation(self.db.conn, step_id, completed_on, actual, mode=getattr(self.db,"admin_mode",None), inference_plan=plan)
                except (WorkOrderOperationError, WorkOrderQuantityError, WorkOrderHandoffError) as exc:
                    QMessageBox.warning(self, "工程完了", str(exc)); return
                self.on_change()
                return
            processed, good, defective = quantity_totals(self.db.conn, step_id)
            if processed == 0:
                QMessageBox.information(self, "工程完了", "数量実績が未登録です。続けて登録してください。キャンセルすると完了しません。")
                if not self._register_quantity_for_operation(step_id):
                    return
            elif available_input_quantity(self.db.conn, step_id) > 0:
                if QMessageBox.question(self, "工程完了", "追加の数量実績を登録しますか？", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
                    if not self._register_quantity_for_operation(step_id):
                        return
            processed, good, defective = quantity_totals(self.db.conn, step_id)
            if QMessageBox.question(self, "工程完了確認", f"累計処理：{processed}個／良品：{good}個／不良：{defective}個\nこの実績で工程を完了しますか？（登録済み実績はキャンセルしても保持されます）", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        try:
            update_order_operation_state(self.db.conn, step_id, state, completed_on, mode=getattr(self.db,"admin_mode",None), sync_procurement=True, require_quantity=True)
        except WorkOrderOperationError as exc:
            QMessageBox.warning(self, "工程状態", str(exc)); return
        self.on_change()
        if state == "着手中" and current == "完了":
            # Reopen the existing editor, not a second quantity-entry workflow.
            # The state change has committed; closing the editor retains actuals.
            for i in range(self.operation_table.rowCount()):
                item = self.operation_table.item(i, 0)
                if item is not None and item.data(Qt.UserRole) == step_id:
                    self.operation_table.selectRow(i)
                    self.open_operation_details()
                    break
            else:
                QMessageBox.information(self, "工程実績管理", "完了解除しました。対象工程を再選択して実績を確認してください。")
        if state == "着手中" and current == "未着手" and available_input_quantity(self.db.conn, step_id) > 0:
            if QMessageBox.question(self, "数量実績", "続けて数量実績を登録しますか？", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
                self._register_quantity_for_operation(step_id)


class ManufacturingWidget(QWidget):
    """加工・組立実績の独立管理。手配ステータスは更新しない。"""
    def __init__(self, db, on_change):
        super().__init__()
        self.db = db
        self.on_change = on_change
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        self.part_search = QLineEdit()
        self.part_search.setPlaceholderText("選択した項目で検索（部分一致・空白区切りAND）")
        self.part_search.setClearButtonEnabled(True)
        self.part_search.setMinimumWidth(230)
        self.part_search.textChanged.connect(self.filter_part_candidates)
        self.search_field = QComboBox()
        self.search_field.addItem("すべての項目", "all")
        # 部品情報および実際の工程表にある項目から検索対象を選べる。
        self._part_field_names = ("製番", "組立工程", "品番", "品名")
        self._step_field_names = ("工程順", "作業内容", "担当区分", "担当部署／発注先", "工程状態", "着手可否", "完了日")
        for field in self._part_field_names + self._step_field_names:
            self.search_field.addItem(field, field)
        self.search_field.currentIndexChanged.connect(self.filter_part_candidates)
        self.include_completed = QCheckBox("完了品も表示")
        self.include_completed.setChecked(True)  # 従来の表示候補を初期状態で維持
        self.include_completed.toggled.connect(self.filter_part_candidates)
        self.part_combo = QComboBox()
        self.part_combo.setMinimumWidth(300)
        self.part_combo.currentIndexChanged.connect(self.refresh_steps)
        self._all_part_candidates = []
        reload_btn = _mes_action_button(QPushButton("部品一覧を更新"))
        reload_btn.clicked.connect(self.refresh)
        top.addWidget(QLabel("検索対象")); top.addWidget(self.search_field)
        top.addWidget(QLabel("キーワード")); top.addWidget(self.part_search, 1)
        layout.addLayout(top)
        part_row = QHBoxLayout()
        part_row.addWidget(self.include_completed)
        part_row.addWidget(QLabel("対象部品")); part_row.addWidget(self.part_combo, 2)
        part_row.addWidget(reload_btn)
        layout.addLayout(part_row)
        note = QLabel("加工・組立の4状態は手配ステータス（未手配～出庫済）とは独立しています。"
                      "前工程の完了後も、次工程は自動着手しません。")
        note.setWordWrap(True); layout.addWidget(note)
        self.step_table = QTableWidget(0, 7)
        self.step_table.setHorizontalHeaderLabels(["工程順", "作業内容", "担当区分", "担当部署／発注先", "工程状態", "着手可否", "完了日"])
        self.step_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.step_table.setSelectionMode(QTableWidget.SingleSelection)
        self.step_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.step_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.step_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.step_table, 1)
        layout.addWidget(_mes_action_heading("選択工程の操作"))
        actions = QHBoxLayout()
        add_btn = _mes_action_button(QPushButton("工程を登録"), "primary")
        add_btn.clicked.connect(self.add_operation)
        owner_btn = _mes_action_button(QPushButton("担当区分を設定"))
        owner_btn.clicked.connect(self.edit_owner)
        state_btn = _mes_action_button(QPushButton("工程状態を変更"), "primary")
        state_btn.clicked.connect(self.edit_state)
        for btn in (add_btn, owner_btn, state_btn): actions.addWidget(btn)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.flow_label = QLabel("")
        self.flow_label.setWordWrap(True)
        layout.addWidget(self.flow_label)
        layout.addWidget(_mes_action_heading("検査・物流の操作"))
        milestones = QHBoxLayout()
        milestone_btn = _mes_action_button(QPushButton("次の検査・物流実績を登録"), "primary")
        milestone_btn.clicked.connect(self.add_milestone)
        milestones.addWidget(milestone_btn); milestones.addStretch(1)
        layout.addLayout(milestones)
        self.refresh()

    def _part_id(self):
        return self.part_combo.currentData()

    def _selected_step_id(self):
        items = self.step_table.selectedItems()
        return items[0].data(Qt.UserRole) if items else None

    def _error(self, exc):
        QMessageBox.warning(self, "工程管理", str(exc))

    @staticmethod
    def _search_normalize(value):
        return unicodedata.normalize("NFKC", str(value or "")).casefold()

    def refresh(self):
        """検索用データをキャッシュ。入力のたびにDBへ照会しない。"""
        current = self._part_id()
        rows = self.db.conn.execute("""SELECT p.id, o.production_no, o.assembly_process,
                                             p.part_no, p.part_name
                                      FROM parts p JOIN production_orders o ON o.id=p.production_order_id
                                      ORDER BY o.production_no, o.assembly_process, p.part_no""").fetchall()
        self._all_part_candidates = []
        for r in rows:
            part_id = r[0]
            fields = dict(zip(self._part_field_names, (r[1], r[2], r[3], r[4])))
            steps = list_steps(self.db.conn, part_id)
            step_rows = []
            for step in steps:
                ready = can_start(self.db.conn, step[0]) if step[3] == "未着手" else False
                step_rows.append(dict(zip(self._step_field_names, (
                    str(step[1]), step[2], step[4] or "未設定", step[5] or "",
                    step[3], ("可能" if ready else "不可") if step[3] == "未着手" else "－",
                    step[6] or "",
                ))))
            self._all_part_candidates.append({
                "id": part_id,
                "label": f"{r[1]} / {r[2]} / {r[3]} {r[4]}",
                "part": fields,
                "steps": step_rows,
                "completed": bool(steps) and all(step[3] == "完了" for step in steps),
            })
        self.filter_part_candidates(preferred_id=current)

    def filter_part_candidates(self, *_args, preferred_id=None):
        """部品候補だけを絞る。工程実績・DBの内容は変更しない。"""
        tokens = [self._search_normalize(word) for word in self.part_search.text().split() if word]
        field = self.search_field.currentData() or "all"
        include_completed = self.include_completed.isChecked()
        old_id = self._part_id() if preferred_id is None else preferred_id
        candidates = []
        for item in self._all_part_candidates:
            if not include_completed and item["completed"]:
                continue
            if field in self._part_field_names:
                values = [item["part"].get(field, "")]
            elif field in self._step_field_names:
                values = [row.get(field, "") for row in item["steps"]]
            else:
                values = list(item["part"].values())
                for row in item["steps"]:
                    values.extend(row.values())
            content = self._search_normalize(" ".join(str(v) for v in values))
            if all(token in content for token in tokens):
                candidates.append(item)
        self.part_combo.blockSignals(True)
        self.part_combo.clear()
        for item in candidates:
            self.part_combo.addItem(item["label"], item["id"])
        index = self.part_combo.findData(old_id) if old_id is not None else -1
        if index >= 0:
            self.part_combo.setCurrentIndex(index)
        elif not tokens and include_completed and candidates:
            # 全件表示なら従来どおり最初の部品を表示する。
            self.part_combo.setCurrentIndex(0)
        else:
            # 条件変更により別部品を誤選択しない。
            self.part_combo.setCurrentIndex(-1)
        self.part_combo.blockSignals(False)
        self.refresh_steps()

    def refresh_steps(self, *_):
        self.step_table.setRowCount(0)
        part_id = self._part_id()
        if part_id is None:
            self.flow_label.setText("検索候補がありません。条件を変えるか、対象部品を選択してください。")
            return
        steps = list_steps(self.db.conn, part_id)
        for i, step in enumerate(steps):
            self.step_table.insertRow(i)
            ready = can_start(self.db.conn, step[0])
            start_label = ("可能" if ready else "不可") if step[3] == "未着手" else "－"
            columns = [str(step[1]), step[2], step[4] or "未設定", step[5] or "",
                       step[3], start_label, step[6] or ""]
            for col, value in enumerate(columns):
                cell = QTableWidgetItem(value)
                cell.setData(Qt.UserRole, step[0])
                self.step_table.setItem(i, col, cell)
        milestone = next_milestone(self.db.conn, part_id)
        if not steps:
            message = "加工・組立工程は未登録です。購入などの手配行は自動的に加工工程へ変換しません。"
        elif milestone == "納品":
            message = "最終工程は社外。完了済みのため納品実績を登録できます。検査は納品後に可能です。"
        elif milestone == "検査合格":
            message = "検査・検品に着手できます。検査合格は自動登録されません。"
        elif milestone:
            message = f"次に登録できる実績：{milestone}"
        elif all(s[3] == '完了' for s in steps):
            message = "検査・供給の全実績が完了しています。"
        else:
            message = "工程の完了条件を満たすと次の作業・検査が可能になります。"
        self.flow_label.setText(message)

    def add_operation(self):
        part_id = self._part_id()
        if part_id is None: return
        order, ok = QInputDialog.getInt(self, "加工工程登録", "工程順", 10, 0, 999999, 1)
        if not ok: return
        name, ok = QInputDialog.getText(self, "加工工程登録", "作業内容（加工・組立）")
        if not ok: return
        kind, ok = QInputDialog.getItem(self, "担当区分", "社内／社外", list(OWNERS), 0, False)
        if not ok: return
        owner, ok = QInputDialog.getText(self, "担当", "担当部署／発注先")
        if not ok: return
        try:
            add_step(self.db.conn, part_id, order, name, kind, owner)
        except (FlowError, ValueError) as exc:
            self._error(exc); return
        self.on_change()

    def edit_owner(self):
        step_id = self._selected_step_id()
        if step_id is None:
            self._error("工程を選択してください"); return
        kind, ok = QInputDialog.getItem(self, "担当区分", "社内／社外", list(OWNERS), 0, False)
        if not ok: return
        owner, ok = QInputDialog.getText(self, "担当", "担当部署／発注先")
        if not ok: return
        try:
            assign_owner(self.db.conn, step_id, kind, owner)
        except FlowError as exc:
            self._error(exc); return
        self.on_change()

    def edit_state(self):
        step_id = self._selected_step_id()
        if step_id is None:
            self._error("工程を選択してください"); return
        state, ok = QInputDialog.getItem(self, "工程状態", "状態", list(STATES), 0, False)
        if not ok: return
        completed_on = None
        if state == "完了":
            completed_on, ok = QInputDialog.getText(self, "工程完了日", "実績日（YYYY-MM-DD）", text=date.today().isoformat())
            if not ok: return
        try:
            set_step_state(self.db.conn, step_id, state, completed_on, mode=getattr(self.db,"admin_mode",None))
        except FlowError as exc:
            self._error(exc); return
        self.on_change()

    def add_milestone(self):
        part_id = self._part_id()
        if part_id is None: return
        next_item = next_milestone(self.db.conn, part_id)
        if next_item is None:
            self._error("現在登録できる検査・物流実績はありません"); return
        if QMessageBox.question(self, "実績登録の確認", f"『{next_item}』の完了実績を登録しますか？") != QMessageBox.Yes:
            return
        day, ok = QInputDialog.getText(self, "実績日", f"{next_item}の実績日（YYYY-MM-DD）", text=date.today().isoformat())
        if not ok: return
        try:
            record_milestone(self.db.conn, part_id, next_item, day)
        except FlowError as exc:
            self._error(exc); return
        self.on_change()


class AssemblyActualsWidget(QWidget):
    """製番内の組立工程・着手遅れ・部品集結状況を確認し、状態を報告する。"""
    part_requested = Signal(int)
    work_order_requested = Signal(int)
    individual_work_order_requested = Signal(int, int)

    def __init__(self, db, on_change):
        super().__init__()
        self.db = db
        self.on_change = on_change
        self._pending = {}
        self._pending_sub = {}
        root = QVBoxLayout(self)
        root.addWidget(_mes_action_heading("組立実績の報告・編集"))
        controls = QHBoxLayout()
        self.production_filter = QComboBox()
        self.production_filter.addItem("全製番", None)
        self.search = QLineEdit()
        self.search.setPlaceholderText("製番・機種・組立工程名で検索")
        self.search.setClearButtonEnabled(True)
        self.state_filter = QComboBox()
        self.state_filter.addItems(["すべて", *ORDER_STATES])
        reload_btn = _mes_action_button(QPushButton("一覧を更新"))
        controls.addWidget(QLabel("製番")); controls.addWidget(self.production_filter)
        controls.addWidget(self.search, 1)
        controls.addWidget(self.state_filter)
        controls.addWidget(reload_btn)
        root.addLayout(controls)
        self.table = QTableWidget(0, 14)
        self.table.setHorizontalHeaderLabels(["製番", "工程順", "機種", "組立工程ID", "組立工程名", "組立区分（マスタ）", "供給先Assy（マスタ）", "部品集結予定", "組立開始予定", "組立完了予定", "状態", "判定", "確定供給先", "Sub Assy物流状態"])
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.table, 3)
        action = _mes_action_button(QPushButton("選択した組立工程の実績状態を変更…"), "primary")
        actions = QHBoxLayout()
        actions.addWidget(action)
        logistics_action = _mes_action_button(QPushButton("Sub Assyの物流状態を変更…"), "primary")
        logistics_action.clicked.connect(self.edit_supply)
        actions.addWidget(logistics_action)
        actions.addStretch()
        root.addLayout(actions)
        root.addWidget(_mes_action_heading("選択工程の未納・未出庫の供給品"))
        self.pending_label = QLabel("組立工程を選択してください。")
        root.addWidget(self.pending_label)
        self.pending_table = QTableWidget(0, 5)
        self.pending_table.setHorizontalHeaderLabels(["品番／組立工程ID", "品名／工程名", "要求数量", "未出庫・要確認経路", "進捗と状態"])
        self.pending_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.pending_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.pending_table.setSelectionMode(QTableWidget.SingleSelection)
        self.pending_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.pending_table.horizontalHeader().setStretchLastSection(True)
        root.addWidget(self.pending_table, 2)
        jump_btn = _mes_action_button(QPushButton("選択した供給品を確認…"), "primary")
        jump_actions=QHBoxLayout()
        jump_actions.addWidget(jump_btn)
        individual_btn=_mes_action_button(QPushButton("選択部品の製作指示を開く…"),"primary")
        individual_btn.clicked.connect(self.open_individual_work_order)
        jump_actions.addWidget(individual_btn)
        jump_actions.addStretch()
        root.addLayout(jump_actions)
        jump_actions=QHBoxLayout()
        bulk_btn=_mes_action_button(QPushButton("選択部品のまとめ手配を確認…"))
        bulk_btn.clicked.connect(self.open_bulk_supply)
        jump_actions.addWidget(bulk_btn)
        work_btn=_mes_action_button(QPushButton("まとめ手配の製作指示を確認…"))
        work_btn.clicked.connect(self.open_bulk_work_order)
        jump_actions.addWidget(work_btn)
        allocation_btn=_mes_action_button(QPushButton("まとめ手配の引当・出庫管理…"),"primary")
        allocation_btn.clicked.connect(self.manage_bulk_allocation)
        jump_actions.addWidget(allocation_btn)
        jump_actions.addStretch()
        root.addLayout(jump_actions)
        self.production_filter.currentIndexChanged.connect(self.apply_filters)
        self.search.textChanged.connect(self.apply_filters)
        self.state_filter.currentTextChanged.connect(self.apply_filters)
        reload_btn.clicked.connect(self.refresh)
        action.clicked.connect(self.edit_state)
        self.table.doubleClicked.connect(self.edit_state)
        self.table.itemSelectionChanged.connect(self.refresh_pending)
        jump_btn.clicked.connect(self.open_part)
        self.pending_table.doubleClicked.connect(self.open_part)
        self.refresh()

    def selected_id(self):
        row = self.table.currentRow()
        if row < 0 or self.table.isRowHidden(row):
            return None
        item = self.table.item(row, 0)
        return item.data(Qt.UserRole) if item is not None else None

    def refresh(self):
        old_id = self.selected_id()
        old_production = self.production_filter.currentData()
        rows = self.db.list_orders()
        names = assembly_process_names(self.db.conn, rows)
        supplies = supply_records(self.db.conn)
        deemed=defaultdict(list)
        for h in self.db.conn.execute("SELECT assembly_order_id,kind,supply_id,old_state,new_state,reported_at FROM assembly_deemed_issue_history ORDER BY id"):
            deemed[h[0]].append(f"{h[5]}：{'部品手配' if h[1]=='proc' else 'Sub Assy'} ID:{h[2]} {h[3]} → {h[4]}")
            if h[1]=="sub": deemed[h[2]].append(f"{h[5]}：供給先組立ID {h[0]} の完了報告による見なし：{h[3]} → {h[4]}")
        order_lookup = {r["id"]:r for r in rows}
        linked = {r[0]: r[1] for r in self.db.conn.execute("""SELECT l.production_order_id,m.id
            FROM assembly_plan_master_links l JOIN assembly_process_masters m ON m.id=l.master_id""")}
        masters = {r['id']: r for r in self.db.conn.execute('SELECT id,series,process_order,process_name,assembly_kind,supply_to_master_id FROM assembly_process_masters')}
        master_ids = {(r['series'],format_assembly_master_id(r['id'])): r['id'] for r in masters.values()}
        def master(r):
            return masters.get(linked.get(r['id'], master_ids.get((r['series'],r['assembly_process']))))
        def seq(r):
            m = master(r)
            return m['process_order'] if m is not None else None
        rows = sorted(rows, key=lambda r: (r['production_no'], seq(r) is None, seq(r) or 0, r['id']))
        _, covered = bulk_progress_view(self.db.conn)
        from bulk_issue import issue_index
        self._issue_counts = issue_index(self.db.conn)
        self._pending = pending_parts(self.db.progress_tree_rows(), covered, self._issue_counts)
        self._visible_supply = pending_parts(self.db.progress_tree_rows(), covered, self._issue_counts, include_issued=True, include_unissued=True)
        self._pending_sub = pending_sub_assys(self.db.conn, rows)
        self._visible_sub = pending_sub_assys(self.db.conn, rows, include_unissued=True)
        self._route_rows = defaultdict(list)
        for r in self.db.list_procurements():
            self._route_rows[r['part_id']].append(r)
        self._covered = covered
        self._bulk_execution = bulk_execution_index(self.db.conn)
        from bulk_allocation import allocation_index
        self._allocation_counts=allocation_index(self.db.conn)
        self._completed_ids = completed_procurement_ids(self.db.conn)
        self._started_ids = started_procurement_ids(self.db.conn)
        self._status_progress = _progress_master(self.db.conn)
        self.production_filter.blockSignals(True)
        self.production_filter.clear(); self.production_filter.addItem("全製番", None)
        for number in sorted({r['production_no'] for r in rows}):
            self.production_filter.addItem(number, number)
        idx = self.production_filter.findData(old_production)
        self.production_filter.setCurrentIndex(max(0,idx))
        self.production_filter.blockSignals(False)
        self.table.blockSignals(True)
        self.table.setRowCount(len(rows))
        self.table.clearSelection(); self.table.setCurrentCell(-1,-1)
        for i,r in enumerate(rows):
            warn=assembly_warning(r,len(self._pending.get(r['id'],())),date.today(),len(self._pending_sub.get(r['id'],())))
            m = master(r)
            kind = m['assembly_kind'] if m is not None else None
            destination = masters.get(m['supply_to_master_id']) if m is not None else None
            target_label = (f"{format_assembly_master_id(destination['id'])} / {destination['process_name']}"
                            if destination is not None else ('未設定' if kind == 'Sub Assy' else '—'))
            vals=[r['production_no'],seq(r),r['series'],r['assembly_process'],names[r['id']],kind or '未設定',target_label,
                  r['parts_completion_date'],r['assembly_start_date'],r['assembly_finish_date'],r['state'],warn+('／' if warn else '')+'見なし履歴あり' if deemed.get(r['id']) else warn]
            saved = supplies.get(r['id'])
            confirmed = order_lookup.get(saved[0]) if saved else None
            vals.extend([f"{confirmed['production_no']} / {confirmed['assembly_process']} / {names[confirmed['id']]}" if confirmed is not None else '—',
                         f"{saved[1]} ({LOGISTICS_PERCENT.get(saved[1],0)}%)" if saved else ('納入前' if kind=='Sub Assy' else '—')])
            for j,value in enumerate(vals):
                item=QTableWidgetItem(str(value if value is not None else ''))
                item.setData(Qt.UserRole,int(r['id']))
                if j==10:
                    item.setForeground(_mes_status_qcolor({'計画':'black','進行中':'darkorange','完了':'green','保留':'purple'}.get(value,'black')))
                if j==11 and warn: item.setForeground(_mes_status_qcolor('red'))
                if j in (10,11,13) and deemed.get(r['id']):
                    item.setToolTip("見なし出庫・完了の報告履歴（実際の日付は未確認）\n"+"\n".join(deemed[r['id']]))
                self.table.setItem(i,j,item)
        self.table.blockSignals(False)
        self.apply_filters()
        if old_id is not None:
            for i in range(self.table.rowCount()):
                if self.table.item(i,0).data(Qt.UserRole)==old_id and not self.table.isRowHidden(i):
                    self.table.selectRow(i); break
        self.refresh_pending()

    def apply_filters(self,*_):
        words=[unicodedata.normalize('NFKC',w).casefold() for w in self.search.text().split()]
        state=self.state_filter.currentText(); production=self.production_filter.currentData()
        for i in range(self.table.rowCount()):
            content=unicodedata.normalize('NFKC',' '.join(self.table.item(i,j).text() for j in range(7))).casefold()
            self.table.setRowHidden(i,not (all(w in content for w in words) and
                (state=='すべて' or self.table.item(i,10).text()==state) and
                (production is None or self.table.item(i,0).text()==production)))
        self.refresh_pending()

    def refresh_pending(self):
        self.pending_table.setRowCount(0)
        oid=self.selected_id()
        if oid is None:
            self.pending_label.setText('組立工程を選択してください。'); return
        items=self._visible_supply.get(oid,[])
        subs=self._visible_sub.get(oid,[])
        self.pending_label.setText(f"納品未確認：部品 {len(self._pending.get(oid,[]))}件／Sub Assy {len(self._pending_sub.get(oid,[]))}件　（一覧は出庫前まで表示。まとめ手配は出庫済も表示）")
        for part in items:
            pid=part['part_id']
            route_text=route_progress_text(self._route_rows.get(pid,[]),self._completed_ids,
                self._status_progress,self._started_ids,covered=pid in self._covered)
            if pid in self._covered:
                supply=self._covered[pid]
                route_text=bulk_execution_text(supply['number'],supply['quantity'],self._bulk_execution.get(supply['id'],[]))
                route_text += f"／この製番の引当 {self._allocation_counts.get(pid,0)}/{part['quantity']}個／出庫 {self._issue_counts.get(pid,0)}/{part['quantity']}個"
            vals=[part['part_no'],part['part_name'],part['quantity'], '／'.join(f'{label}：{status}' for label,status in part['checks']),route_text]
            self._append_pending(vals,'part',pid)
        for sub in subs:
            vals=[sub['code'],'Sub Assy：'+sub['name'],'—',sub['reason'],f"{sub['state']} ／ {sub['stage']}"]
            self._append_pending(vals,'sub',sub['order_id'])

    def _append_pending(self, vals, kind, key):
        i=self.pending_table.rowCount()
        self.pending_table.insertRow(i)
        for j,value in enumerate(vals):
            cell=QTableWidgetItem(str(value if value is not None else ''))
            cell.setData(Qt.UserRole,key)
            cell.setData(Qt.UserRole+1,kind)
            self.pending_table.setItem(i,j,cell)

    def focus_order(self, oid):
        for i in range(self.table.rowCount()):
            if self.table.item(i,0).data(Qt.UserRole)==oid:
                self.search.clear()
                self.state_filter.setCurrentText('すべて')
                production=self.table.item(i,0).text()
                idx=self.production_filter.findData(production)
                self.production_filter.setCurrentIndex(max(0,idx))
                self.apply_filters()
                self.table.selectRow(i)
                self.table.scrollToItem(self.table.item(i,0))
                self.refresh_pending()
                return True
        return False

    def open_part(self,*_):
        items=self.pending_table.selectedItems()
        if not items:
            QMessageBox.information(self,'組立実績','確認する供給品を選択してください。'); return
        key=items[0].data(Qt.UserRole)
        if items[0].data(Qt.UserRole+1)=='sub':
            if key is None or not self.focus_order(int(key)):
                QMessageBox.information(self,'組立実績','供給工程を一意に特定できません。組立工程マスタと展開を確認してください。')
            return
        self.part_requested.emit(int(key))

    def open_individual_work_order(self):
        selected=self.pending_table.selectedItems()
        if not selected or selected[0].data(Qt.UserRole+1)!='part':
            QMessageBox.information(self,'組立実績','対象部品を選択してください。Sub Assyは供給品を確認から移動してください。')
            return
        self.individual_work_order_requested.emit(int(selected[0].data(Qt.UserRole)),0)

    def selected_bulk(self):
        selected=self.pending_table.selectedItems()
        if not selected or selected[0].data(Qt.UserRole+1)!='part':
            QMessageBox.information(self,'組立実績','まとめ手配の対象部品を選択してください。')
            return None
        supply=self._covered.get(selected[0].data(Qt.UserRole))
        if not supply:
            QMessageBox.information(self,'組立実績','この部品は有効なまとめ手配の対象ではありません。')
        return supply

    def open_bulk_supply(self):
        supply=self.selected_bulk()
        if supply:
            self.part_requested.emit(-int(supply['id']))

    def open_bulk_work_order(self):
        supply=self.selected_bulk()
        if not supply: return
        rows=self._bulk_execution.get(supply['id'],[])
        if not rows:
            QMessageBox.information(self,'組立実績','まとめ手配の製作指示はありません。')
            return
        if len(rows)>1:
            options=[f"{r.number}（指示 {r.planned}個）" for r in rows]
            value,ok=QInputDialog.getItem(self,'製作指示の選択','確認する製作指示',options,0,False)
            if not ok: return
            selected=rows[options.index(value)]
        else: selected=rows[0]
        self.work_order_requested.emit(selected.work_order_id)

    def manage_bulk_allocation(self):
        supply=self.selected_bulk()
        if not supply: return
        from bulk_allocation_ui import show_bulk_allocation_dialog
        if show_bulk_allocation_dialog(self,self.db.conn,supply['id'],getattr(self.db,'admin_mode',None),self.pending_table.selectedItems()[0].data(Qt.UserRole)):
            self.on_change()

    def edit_supply(self, *_):
        oid = self.selected_id()
        if oid is None:
            QMessageBox.information(self,"組立実績","対象のSub Assyを選択してください。"); return
        try:
            saved = supply_records(self.db.conn).get(oid)
            target, old = saved if saved else (resolve_supply_target(self.db.conn,oid),'納入前')
            if self.db.get_order(oid)['state'] != '完了':
                raise ValueError("Sub Assyの組立工程を完了してから物流状態を変更してください。")
            destination = self.db.get_order(target)
            if destination is None:
                raise ValueError("供給先が見つかりません。")
            stage, ok = QInputDialog.getItem(self,"Sub Assy物流状態",
                f"供給先：{destination['production_no']} / {destination['assembly_process']}\n物流状態（数量実績は変更しません）",
                list(ASSEMBLY_LOGISTICS_STATES),ASSEMBLY_LOGISTICS_STATES.index(old),False)
            if not ok or stage == old: return
            if ASSEMBLY_LOGISTICS_STATES.index(stage) < ASSEMBLY_LOGISTICS_STATES.index(old):
                if not getattr(getattr(self.db,'admin_mode',None),'enabled',False):
                    raise ValueError("物流状態の巻き戻しには管理者モードが必要です。")
                if QMessageBox.question(self,"管理者：物流状態の巻き戻し",f"{old} → {stage} に変更します。供給先は維持します。",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
                    return
            update_supply_stage(self.db.conn,oid,old,stage,mode=getattr(self.db,'admin_mode',None),expected_target=target)
        except (ValueError,sqlite3.Error) as exc:
            QMessageBox.warning(self,"Sub Assy物流状態",str(exc)); return
        self.on_change()

    def edit_state(self, *_):
        order_id = self.selected_id()
        if order_id is None:
            QMessageBox.information(self, "組立実績", "対象の組立工程を選択してください。")
            return
        row = self.db.get_order(order_id)
        if row is None or not str(row["assembly_process"] or "").strip():
            QMessageBox.warning(self, "組立実績", "組立工程を展開してから実績を登録してください。")
            return
        old = row["state"]
        state, ok = QInputDialog.getItem(self, "組立実績", f'{row["production_no"]} / {row["assembly_process"]} の状態',
            ORDER_STATES, ORDER_STATES.index(old) if old in ORDER_STATES else 0, False)
        if not ok or old == state:
            return
        try:
            from assembly_completion import preview_completion
            mode=getattr(self.db,'admin_mode',None)
            approved=None
            if old=='完了':
                if not getattr(mode,'enabled',False):
                    raise ValueError("組立完了の巻き戻しには管理者モードが必要です。")
                if QMessageBox.question(self,"管理者：組立完了の巻き戻し",
                    "組立状態を巻き戻します。供給品の出庫状態・実績は自動で戻しません。実行しますか？",
                    QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes: return
            if state=='完了':
                items=preview_completion(self.db.conn,order_id)
                if items:
                    details="\n".join(f"{i.label}：{i.status}"+(f"（{i.error}）" if i.error else "") for i in items)
                    if any(i.error for i in items):
                        QMessageBox.warning(self,"組立完了：供給確認が必要",details); return
                    dlg=QMessageBox(QMessageBox.Question,"組立完了：見なし出庫の確認",
                        "未出庫の供給品があります。以下を見なし出庫済にして組立を完了しますか？\n"
                        "未完了のSub Assyは組立完了も見なします。数量・納品日は変更しません。",
                        QMessageBox.Yes|QMessageBox.No,self)
                    dlg.setDetailedText(details)
                    dlg.setInformativeText(details if len(details)<800 else details[:800]+"…（詳細を表示して全件確認してください）")
                    dlg.setDefaultButton(QMessageBox.No)
                    if dlg.exec()!=QMessageBox.Yes: return
                    approved=items
            update_assembly_state(self.db.conn, order_id, old, state, mode=mode, approved=approved)
        except (ValueError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "組立実績", str(exc))
            return
        self.on_change()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__(); self.db=Database(DB_PATH)
        self.admin_mode = AdminMode()
        self.db.admin_mode = self.admin_mode
        self.setWindowTitle(f"生産管理アプリ | {APP_NAME} v{APP_VERSION}"); self.resize(1480,900)
        self.tabs = QTabWidget()
        self.dashboard = DashboardWidget(self.db)
        self.progress_tree = ProgressTreeWidget(self.db, self.refresh_all)
        self.orders = OrdersWidget(self.db, self.refresh_all)
        self.bom = BomWidget(self.db, self.refresh_all)
        self.procurements = ProcurementsWidget(self.db, self.refresh_all)
        self.basic_masters = BasicMastersWidget(self.db, self.refresh_all)
        self.masters = MastersWidget(self.db, self.refresh_all)
        self.assembly_actuals = AssemblyActualsWidget(self.db, self.refresh_all)
        self.work_orders = WorkOrdersWidget(self.db, self.refresh_all)
        self.navigation = WorkflowNavigation(self.tabs, self, QTabWidget)
        self.setCentralWidget(self.tabs)
        self.procurements.supply_requested.connect(self.open_supply_in_tree)
        self.assembly_actuals.part_requested.connect(self.open_supply_in_tree)
        self.assembly_actuals.work_order_requested.connect(self.open_issued_work_order)
        self.assembly_actuals.individual_work_order_requested.connect(self.open_individual_work_order)
        self.progress_tree.individual_work_order_requested.connect(self.open_individual_work_order)
        self.procurements.work_order_issued.connect(self.open_issued_work_order)
        self.dashboard.procurement_requested.connect(self.open_procurement_in_tree)
        self.dashboard.assembly_requested.connect(self.open_assembly_actual)
        self.dashboard.bottleneck_requested.connect(self.open_bottleneck_details)
        refresh_action=QAction("すべて更新",self); refresh_action.triggered.connect(self.refresh_all); self.menuBar().addAction(refresh_action)
        data_action=QAction("一括データ管理",self); data_action.triggered.connect(lambda: open_data_management(self, self.db, self.refresh_all, "orders")); self.menuBar().addAction(data_action)
        excel_action=QAction("Excel共有出力",self); excel_action.setShortcut("Ctrl+Shift+E"); excel_action.triggered.connect(lambda: export_excel_snapshot(self, self.db)); self.menuBar().addAction(excel_action)
        appearance_menu = self.menuBar().addMenu("表示")
        self.dark_mode_action = QAction("ダークモード", self)
        self.dark_mode_action.setCheckable(True)
        self.dark_mode_action.setChecked(self._dark_theme_enabled())
        self.dark_mode_action.toggled.connect(self.set_dark_theme)
        appearance_menu.addAction(self.dark_mode_action)
        self.setStatusBar(QStatusBar())
        self.mode_indicator = QLabel(self)
        self.statusBar().addPermanentWidget(self.mode_indicator)
        mode_menu = self.menuBar().addMenu("操作モード")
        self.admin_mode_action = QAction("管理者モード", self)
        self.admin_mode_action.setCheckable(True)
        mode_menu.addAction(self.admin_mode_action)
        self.admin_mode_action.toggled.connect(self.set_admin_mode)
        self._display_admin_mode()
        self.refresh_all()

    def _display_admin_mode(self):
        enabled = self.admin_mode.enabled
        previous = self.admin_mode_action.blockSignals(True)
        try:
            self.admin_mode_action.setChecked(enabled)
        finally:
            self.admin_mode_action.blockSignals(previous)
        mode = "管理者モード" if enabled else "通常モード"
        self.mode_indicator.setText(mode)
        self.mode_indicator.setStyleSheet("background: #a65a00; color: white; padding: 3px 8px; font-weight: bold;" if enabled else "")
        self.setWindowTitle(f"生産管理アプリ | {APP_NAME} v{APP_VERSION}" + (" [管理者モード]" if enabled else ""))

    def set_admin_mode(self, requested):
        confirmed = False
        if requested and not self.admin_mode.enabled:
            confirmed = QMessageBox.question(
                self, "管理者モードへの切替",
                "管理者モードに切り替えますか？\n"
                "製作指示の完全削除・個別手配の状態巻き戻しが可能になります。影響範囲を確認してください。\n"
                "このモードは認証機能ではありません。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes
        self.admin_mode.set_enabled(requested, confirmed=confirmed)
        self._display_admin_mode()

    @staticmethod
    def _dark_theme_enabled() -> bool:
        value = QSettings(THEME_ORGANIZATION, THEME_APPLICATION).value("ui/dark_mode", True)
        return str(value).lower() in ("true", "1", "yes")

    def set_dark_theme(self, enabled: bool) -> None:
        _apply_mes_theme(QApplication.instance(), enabled)
        QSettings(THEME_ORGANIZATION, THEME_APPLICATION).setValue("ui/dark_mode", enabled)
        self.statusBar().showMessage("表示テーマ：" + ("ダーク" if enabled else "ライト"), 4000)
    def open_individual_work_order(self, part_id, procurement_id):
        from supply_work_order_navigation import work_order_targets
        targets=work_order_targets(self.db.conn,part_id,procurement_id or None)
        if not targets:
            QMessageBox.information(self,"製作指示","該当する個別・追加手配の製作指示がありません。手配タブで指示発行を確認してください。まとめ手配の場合は組立実績のまとめ手配・引当管理を使用してください。")
            return
        chosen=targets[0]
        if len(targets)>1:
            labels=[t.label for t in targets]
            value,ok=QInputDialog.getItem(self,"製作指示の選択","対象の手配経路と製作指示",labels,0,False)
            if not ok: return
            chosen=targets[labels.index(value)]
        self.open_issued_work_order(chosen.work_order_id)
        if self.work_orders.selected_order_id()!=chosen.work_order_id: return
        if chosen.operation_id is not None:
            table=self.work_orders.operation_table
            for i in range(table.rowCount()):
                if table.item(i,0).data(Qt.UserRole)==chosen.operation_id:
                    table.selectRow(i)
                    table.scrollToItem(table.item(i,0))
                    break
        self.statusBar().showMessage("製作指示で工程実績・納品実績・物流状態を更新できます。",8000)

    def open_issued_work_order(self, oid):
        # Navigation from procurement must not be blocked by an earlier filter.
        self.work_orders.clear_order_search()
        table = self.work_orders.table
        for i in range(table.rowCount()):
            if table.item(i, 0).data(Qt.UserRole) == oid:
                self.navigation.open_page(self.work_orders)
                table.selectRow(i)
                table.scrollToItem(table.item(i, 0))
                break

    def open_assembly_actual(self, order_id: int) -> None:
        if self.assembly_actuals.focus_order(order_id):
            self.navigation.open_page(self.assembly_actuals)
            self.assembly_actuals.table.scrollToItem(self.assembly_actuals.table.currentItem())
            self.statusBar().showMessage("対象の組立実績を表示しました", 5000)
        else:
            QMessageBox.information(self, "対象が見つかりません", "組立工程が現在のデータに存在しません。再読み込みしてください。")

    def open_supply_in_tree(self, key: int) -> None:
        if self.progress_tree.focus_supply(key):
            self.navigation.open_page(self.progress_tree)
            self.progress_tree.tree.scrollToItem(self.progress_tree.tree.currentItem())
            self.statusBar().showMessage("手配対象の進捗を表示しました", 5000)
        else:
            QMessageBox.information(self, "対象が見つかりません", "手配対象が現在のデータに存在しません。再読み込みしてください。")

    def open_procurement_in_tree(self, procurement_id: int) -> None:
        """ダッシュボードの要対応行から該当手配工程を開く。"""
        if self.progress_tree.focus_procurement(procurement_id):
            self.navigation.open_page(self.progress_tree)
            self.statusBar().showMessage(f"手配工程 ID:{procurement_id} を表示しました", 5000)
        else:
            QMessageBox.information(self, "対象が見つかりません", "指定された手配工程は現在のデータに存在しません。再読み込みしてください。")

    def open_bottleneck_details(self, processing_details: str) -> None:
        """集計から各工程の問題一覧を表示し、選択された工程へ遷移する。"""
        dialog = BottleneckDetailsDialog(self.db, processing_details, self)
        if dialog.exec() == QDialog.Accepted and dialog.selected_procurement_id is not None:
            self.open_procurement_in_tree(dialog.selected_procurement_id)

    def refresh_all(self):
        self.orders.refresh(); self.bom.refresh(); self.procurements.refresh(); self.work_orders.refresh(); self.assembly_actuals.refresh(); self.basic_masters.refresh(); self.masters.refresh(); self.dashboard.refresh(); self.progress_tree.refresh()
        self.statusBar().showMessage(f"更新: {datetime.now().strftime('%Y/%m/%d %H:%M:%S')}  DB: {DB_PATH}",5000)


def main():
    app = QApplication(sys.argv)
    initial_dark = MainWindow._dark_theme_enabled()
    _apply_mes_theme(app, initial_dark)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
