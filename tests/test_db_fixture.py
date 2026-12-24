"""Synthetic test-only database. No application database or GUI imports.

Base table definitions mirror Fix22-D3; update alongside schema migrations.
Each call creates an independent in-memory database with fictional rows.
"""
import sqlite3
from additional_procurement_schema import ensure_additional_procurement_schema
from assembly_master_store import ensure_assembly_master_tables
from item_master import ensure_item_master
from assembly_plan_expansion import ensure_assembly_plan_links

BASE_SCHEMA = """
CREATE TABLE production_orders (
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
                witness_date TEXT,
                shipping_date TEXT,
                priority INTEGER NOT NULL DEFAULT 3,
                state TEXT NOT NULL DEFAULT '計画',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL, assembly_finish_date TEXT,
                UNIQUE(production_no, assembly_process)
            );
CREATE TABLE parts (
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
CREATE TABLE procurements (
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
                updated_at TEXT NOT NULL, planned_start_date TEXT, requested_due_date TEXT, response_due_date TEXT,
                UNIQUE(part_id, process_order),
                FOREIGN KEY(part_id)
                    REFERENCES parts(id)
                    ON UPDATE CASCADE ON DELETE CASCADE
            );
CREATE TABLE route_masters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                part_no TEXT NOT NULL,
                route_name TEXT NOT NULL DEFAULT '標準工程',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(part_no, route_name)
            );
CREATE TABLE route_master_steps (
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
"""


def make_test_db(*, row_factory=None):
    conn = sqlite3.connect(':memory:')
    conn.row_factory = row_factory
    try:
        conn.execute('PRAGMA foreign_keys=ON')
        conn.executescript(BASE_SCHEMA)
        ensure_additional_procurement_schema(conn)
        ensure_assembly_master_tables(conn)
        ensure_item_master(conn)
        ensure_assembly_plan_links(conn)
        conn.executescript("""
        INSERT INTO assembly_process_masters(id,series,assembly_process,process_order,process_name,lead_time_days,created_at,updated_at)
        VALUES(1,'TEST-MODEL','A',10,'Test assembly A',2,'2026-01-01','2026-01-01'),
              (2,'TEST-MODEL','B',20,'Test assembly B',3,'2026-01-01','2026-01-01');
        INSERT INTO production_orders(id,series,production_no,assembly_process,due_date,parts_completion_date,parts_issue_start_date,parts_issue_end_date,assembly_start_date,assembly_finish_date,created_at,updated_at)
        VALUES(1,'TEST-MODEL','2001','ID-001','2026-12-31','2026-12-21','2026-12-22','2026-12-22','2026-12-23','2026-12-24','2026-01-01','2026-01-01'),
              (2,'TEST-MODEL','2001','ID-002','2026-12-31','2026-12-24','2026-12-25','2026-12-25','2026-12-28','2026-12-30','2026-01-01','2026-01-01'),
              (3,'TEST-MODEL','2003','Legacy','2026-12-31',NULL,NULL,NULL,NULL,NULL,'2026-01-01','2026-01-01');
        INSERT INTO assembly_plan_master_links(production_order_id,master_id,linked_at) VALUES(1,1,'2026-01-01'),(2,2,'2026-01-01');
        INSERT INTO parts(id,production_order_id,part_no,quantity,created_at,updated_at) VALUES(1,1,'TEST-PART',2,'2026-01-01','2026-01-01'),(2,2,'TEST-PART-B',1,'2026-01-01','2026-01-01');
        INSERT INTO procurements(part_id,process_order,processing_details,created_at,updated_at) VALUES(1,10,'Test machining','2026-01-01','2026-01-01'),(2,10,'Test inspection','2026-01-01','2026-01-01');
        INSERT INTO route_masters(id,part_no,created_at,updated_at) VALUES(1,'TEST-PART','2026-01-01','2026-01-01');
        INSERT INTO route_master_steps(route_master_id,processing_details,lead_time_days,created_at,updated_at) VALUES(1,'Test machining',2,'2026-01-01','2026-01-01');
        """)
        return conn
    except BaseException:
        conn.close()
        raise
