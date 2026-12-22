from unittest.mock import MagicMock, patch

import pytest

import db_server


def _fake_connection(fetch_result):
    cursor = MagicMock()
    cursor.execute.return_value = None
    cursor.fetchmany.return_value = fetch_result
    cursor.fetchone.return_value = fetch_result
    cursor.__enter__.return_value = cursor
    cursor.__exit__.return_value = False

    connection = MagicMock()
    connection.cursor.return_value = cursor
    return connection


def test_db_query_runs_select_and_returns_rows() -> None:
    connection = _fake_connection([{"id": 1, "name": "homestead"}])

    with patch.object(db_server, "_connection", return_value=connection):
        result = db_server.db_query("SELECT id, name FROM users")

    assert result["row_count"] == 1
    assert result["rows"] == [{"id": 1, "name": "homestead"}]
    connection.rollback.assert_called_once()
    connection.close.assert_called_once()


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM users",
        "UPDATE users SET name='x'",
        "DROP TABLE users",
        "SELECT * FROM users; DROP TABLE users",
        "SELECT * FROM users WHERE name = 'x' INTO OUTFILE '/tmp/x'",
    ],
)
def test_db_query_rejects_non_read_only_statements(sql: str) -> None:
    with pytest.raises(ValueError):
        db_server.db_query(sql)


def test_db_query_rejects_empty_sql() -> None:
    with pytest.raises(ValueError, match="sql"):
        db_server.db_query("   ")


def test_db_query_rejects_invalid_max_rows() -> None:
    with pytest.raises(ValueError, match="max_rows"):
        db_server.db_query("SELECT 1", max_rows=0)


def test_db_health_reports_version() -> None:
    connection = _fake_connection({"version": "10.11.0-MariaDB"})

    with patch.object(db_server, "_connection", return_value=connection):
        result = db_server.db_health()

    assert result["ok"] is True
    assert result["version"] == "10.11.0-MariaDB"


def test_db_health_reports_connection_failure() -> None:
    with patch.object(db_server, "_connection", side_effect=ConnectionError("offline")):
        result = db_server.db_health()

    assert result["ok"] is False
    assert "offline" in result["error"]
