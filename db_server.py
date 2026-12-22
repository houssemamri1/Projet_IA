"""MCP stdio server exposing read-only access to a MySQL/MariaDB database."""

from __future__ import annotations

import os
import re
from typing import Any

import pymysql
import pymysql.cursors
from mcp.server import MCPServer

DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
DB_PORT = int(os.getenv("DB_PORT", "3306"))
DB_DATABASE = os.getenv("DB_DATABASE", "")
DB_USERNAME = os.getenv("DB_USERNAME", "")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")

# Only single, leading SELECT/SHOW/DESCRIBE/EXPLAIN statements are allowed.
_READ_ONLY_PATTERN = re.compile(r"^\s*(SELECT|SHOW|DESCRIBE|DESC|EXPLAIN)\b", re.IGNORECASE)
_FORBIDDEN_KEYWORDS = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|REPLACE|GRANT|REVOKE|"
    r"CALL|LOCK|UNLOCK|INTO\s+OUTFILE|LOAD_FILE)\b",
    re.IGNORECASE,
)
_MAX_ROWS = 500

mcp = MCPServer(
    "mysql-readonly",
    instructions=(
        "Read-only access to the configured MySQL/MariaDB database. "
        "Use db_health first, then db_query with a single SELECT statement."
    ),
)


def _connection() -> pymysql.connections.Connection:
    return pymysql.connect(
        host=DB_HOST,
        port=DB_PORT,
        user=DB_USERNAME,
        password=DB_PASSWORD,
        database=DB_DATABASE,
        cursorclass=pymysql.cursors.DictCursor,
        read_timeout=10,
        connect_timeout=5,
        autocommit=False,
    )


def _assert_read_only(sql: str) -> None:
    statement = sql.strip().rstrip(";")
    if ";" in statement:
        raise ValueError("Only a single SQL statement is allowed")
    if not _READ_ONLY_PATTERN.match(statement):
        raise ValueError("Only SELECT, SHOW, DESCRIBE or EXPLAIN statements are allowed")
    if _FORBIDDEN_KEYWORDS.search(statement):
        raise ValueError("Statement contains a forbidden keyword")


@mcp.tool()
def db_query(sql: str, params: list[Any] | None = None, max_rows: int = 100) -> dict[str, Any]:
    """Run a read-only SQL query (SELECT/SHOW/DESCRIBE/EXPLAIN) and return matching rows."""
    if not sql.strip():
        raise ValueError("sql must not be empty")
    _assert_read_only(sql)
    if not 1 <= max_rows <= _MAX_ROWS:
        raise ValueError(f"max_rows must be between 1 and {_MAX_ROWS}")

    try:
        connection = _connection()
    except Exception as exc:
        raise RuntimeError(
            f"Could not connect to MySQL at {DB_HOST}:{DB_PORT}/{DB_DATABASE}: {exc}"
        ) from exc

    try:
        with connection.cursor() as cursor:
            cursor.execute(sql.rstrip(";"), params)
            rows = cursor.fetchmany(max_rows)
    finally:
        connection.rollback()
        connection.close()

    return {"row_count": len(rows), "rows": rows}


@mcp.tool()
def db_health() -> dict[str, Any]:
    """Check connectivity to the configured MySQL/MariaDB database."""
    try:
        connection = _connection()
    except Exception as exc:
        return {
            "ok": False,
            "host": DB_HOST,
            "port": DB_PORT,
            "database": DB_DATABASE,
            "error": str(exc),
        }

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT VERSION() AS version")
            version = cursor.fetchone()["version"]
    finally:
        connection.close()

    return {
        "ok": True,
        "host": DB_HOST,
        "port": DB_PORT,
        "database": DB_DATABASE,
        "version": version,
    }


if __name__ == "__main__":
    mcp.run()
