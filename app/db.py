"""
SQLite 数据库连接与安全只读查询沙箱 (app/db.py)
确保所有 AI 生成或前端发起的问数 SQL 在只读模式 (`mode=ro`) 下执行，严防写操作与注入风险。
"""
import os
import re
import sqlite3
import time
from typing import Any

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE_DIR, "data", "drc_research.db")

FORBIDDEN_SQL_PATTERN = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|ATTACH|DETACH|PRAGMA|VACUUM|TRUNCATE)\b",
    re.IGNORECASE,
)


def get_rw_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def get_ro_conn() -> sqlite3.Connection:
    uri = f"file:{DB_PATH}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def execute_safe_readonly_sql(sql: str, params: tuple | list = (), max_rows: int = 200) -> dict[str, Any]:
    cleaned = sql.strip().rstrip(";")
    if not cleaned:
        return {"ok": False, "error": "SQL 语句为空", "columns": [], "rows": []}
    if ";" in cleaned:
        return {"ok": False, "error": "安全策略拦截：禁止多语句拼接执行", "columns": [], "rows": []}
    if not re.match(r"^(SELECT|WITH)\b", cleaned, re.IGNORECASE):
        return {"ok": False, "error": "安全策略拦截：问数沙箱仅允许 SELECT / WITH 只读查询", "columns": [], "rows": []}
    if FORBIDDEN_SQL_PATTERN.search(cleaned):
        return {"ok": False, "error": "安全策略拦截：检测到非只读关键字", "columns": [], "rows": []}

    conn = None
    try:
        conn = get_ro_conn()
        def authorizer(action, arg1, arg2, dbname, trigger):
            if action == sqlite3.SQLITE_READ and str(arg1 or "").lower() in {"p4_pending_custom","p4_review_receipts","p4_dynamic_revisions","golden_qa_cases","eval_runs"}:
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        conn.set_authorizer(authorizer)
        deadline = time.monotonic() + 3
        conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
        cur = conn.execute(cleaned, params)
        cols = [d[0] for d in cur.description] if cur.description else []
        limit=max(1,min(int(max_rows),2000))
        fetched = cur.fetchmany(limit+1)
        truncated=len(fetched)>limit
        fetched=fetched[:limit]
        rows = [dict(zip(cols, r)) for r in fetched]
        return {"ok": True, "columns": cols, "rows": rows, "row_count": len(rows), "truncated": truncated}
    except Exception as e:
        return {"ok": False, "error": str(e), "columns": [], "rows": []}

    finally:
        if conn is not None:
            conn.close()
