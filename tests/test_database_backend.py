from pathlib import Path

import pytest

import config
from memory import database


def test_explicit_path_keeps_isolated_sqlite_even_with_postgres_config(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATABASE_URL", "postgresql://example.invalid/research")
    path = tmp_path / "isolated.db"
    conn = database.connect(path)
    try:
        conn.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("INSERT INTO sample (id, value) VALUES (?, ?)", (1, "ok"))
        conn.commit()
        assert dict(conn.execute("SELECT * FROM sample").fetchone()) == {"id": 1, "value": "ok"}
    finally:
        conn.close()
    assert path.exists()


def test_default_connection_uses_sqlite_without_database_url(tmp_path, monkeypatch):
    path = tmp_path / "default.db"
    monkeypatch.setattr(config, "DATABASE_URL", "")
    monkeypatch.setattr(config, "SQLITE_PATH", path)
    conn = database.connect()
    try:
        assert conn.postgres is False
    finally:
        conn.close()


def test_schema_setup_is_per_postgres_target_and_retries_failure(monkeypatch):
    from memory.note_db import NoteDB

    monkeypatch.setattr(database, "_initialized", {})
    monkeypatch.setattr(config, "DATABASE_URL", "postgresql://example.invalid/first")
    attempts = []

    def initialize(self):
        attempts.append(self._db_path)
        if len(attempts) == 1:
            raise RuntimeError("migration failed")

    monkeypatch.setattr(NoteDB, "_init_schema", initialize)
    with pytest.raises(RuntimeError, match="migration failed"):
        NoteDB()
    NoteDB()
    NoteDB()
    assert attempts == [None, None]
    monkeypatch.setattr(config, "DATABASE_URL", "postgresql://example.invalid/second")
    NoteDB()
    path = Path("explicit.db")
    NoteDB(path)
    NoteDB(path)
    assert attempts == [None, None, None, path, path]


def test_schema_setup_never_caches_account_state(monkeypatch):
    from unittest.mock import Mock
    from memory import accounts

    monkeypatch.setattr(database, "_initialized", {})
    monkeypatch.setattr(config, "DATABASE_URL", "postgresql://example.invalid/test")
    conn = Mock(postgres=True)
    conn.execute.return_value.fetchone.side_effect = [None, (1,)]
    monkeypatch.setattr(database, "connect", lambda path: conn)
    setup = Mock(__module__="memory.accounts")
    monkeypatch.setattr(accounts, "_init_schema", setup)
    assert not accounts.accounts_exist()
    assert accounts.accounts_exist()
    setup.assert_called_once_with(conn)
    conn.commit.assert_called_once()
    assert conn.close.call_count == 2


# --- SQL that means different things in each engine --------------------------
# These check the translation only; connecting to PostgreSQL is not required.

class _FakePostgresConnection:
    postgres = True
    _sql = database.ConnectionAdapter._sql


def _as_postgres(sql: str) -> str:
    return _FakePostgresConnection()._sql(sql)


def test_group_concat_becomes_string_agg():
    """PostgreSQL has no GROUP_CONCAT; the reading list query uses it."""
    translated = _as_postgres(
        "SELECT COUNT(DISTINCT o.session_id) sessions, "
        "GROUP_CONCAT(DISTINCT o.session_id) session_ids FROM paper_occurrences o")
    assert "GROUP_CONCAT" not in translated.upper()
    assert "STRING_AGG(DISTINCT o.session_id, ',')" in translated


def test_sqlite_keeps_its_own_group_concat():
    """Negative control: nothing is rewritten for SQLite."""
    sql = "SELECT GROUP_CONCAT(DISTINCT a) FROM t"
    adapter = database.ConnectionAdapter.__new__(database.ConnectionAdapter)
    adapter.postgres = False
    assert adapter._sql(sql) == sql


def test_autoincrement_becomes_a_serial_column():
    assert "BIGSERIAL PRIMARY KEY" in _as_postgres(
        "CREATE TABLE t (id INTEGER PRIMARY KEY AUTOINCREMENT, a TEXT)")


def test_placeholders_are_converted():
    assert _as_postgres("SELECT * FROM t WHERE a = ? AND b = ?") == \
        "SELECT * FROM t WHERE a = %s AND b = %s"


# --- serverless Postgres (Neon) ---------------------------------------------

def test_a_connect_timeout_is_added_for_serverless_cold_starts(monkeypatch):
    """Neon suspends an idle compute; without this the first connection after
    a quiet spell waits for the OS default."""
    seen = {}
    monkeypatch.setattr(config, "DATABASE_URL",
                        "postgresql://u:p@ep-x-pooler.neon.tech/db?sslmode=require")
    monkeypatch.setattr(database, "_postgres_module",
                        lambda: type("M", (), {"connect": staticmethod(
                            lambda url, autocommit: seen.update(url=url) or object())}))
    database.connect()
    assert seen["url"].endswith(f"&connect_timeout={database.CONNECT_TIMEOUT_S}")
    assert "sslmode=require" in seen["url"]


def test_a_timeout_already_in_the_url_is_left_alone(monkeypatch):
    seen = {}
    monkeypatch.setattr(config, "DATABASE_URL",
                        "postgresql://u:p@host/db?connect_timeout=3")
    monkeypatch.setattr(database, "_postgres_module",
                        lambda: type("M", (), {"connect": staticmethod(
                            lambda url, autocommit: seen.update(url=url) or object())}))
    database.connect()
    assert seen["url"].count("connect_timeout") == 1
    assert seen["url"].endswith("connect_timeout=3")


def test_a_like_pattern_survives_the_placeholder_conversion():
    """psycopg reads a literal % as its own placeholder marker. The cost
    summary's `model LIKE 'local:%'` made every session page 500 on
    PostgreSQL (found 2026-12-28, live on Neon)."""
    translated = _as_postgres(
        "SELECT SUM(CASE WHEN model LIKE 'local:%' THEN 1 ELSE 0 END) local_calls "
        "FROM api_usage_log WHERE session_id = ?")
    assert "'local:%%'" in translated
    assert translated.endswith("session_id = %s")


def test_escaping_does_not_double_the_placeholders_it_creates():
    """Order matters: ? becomes %s after the escaping, never before."""
    assert _as_postgres("SELECT ? , ?") == "SELECT %s , %s"
    assert "%%s" not in _as_postgres("SELECT * FROM t WHERE a LIKE 'x%' AND b = ?")


def test_sqlite_keeps_its_literal_percent():
    adapter = database.ConnectionAdapter.__new__(database.ConnectionAdapter)
    adapter.postgres = False
    sql = "SELECT * FROM t WHERE model LIKE 'local:%' AND id = ?"
    assert adapter._sql(sql) == sql


def test_a_trailing_separator_does_not_become_an_empty_query_part(monkeypatch):
    """A URL pasted into a deployment dashboard can end in "?" or "&".
    Appending to that produced an empty query part, which the driver rejects
    with an error that names neither the variable nor the stray character."""
    cases = {
        "postgresql://u:p@host/db?sslmode=require&": "?sslmode=require&connect_timeout=",
        "postgresql://u:p@host/db?": "?connect_timeout=",
        "postgresql://u:p@host/db?sslmode=require&&": "?sslmode=require&connect_timeout=",
    }
    for stored, expected in cases.items():
        seen = {}
        monkeypatch.setattr(config, "DATABASE_URL", stored)
        monkeypatch.setattr(database, "_postgres_module",
                            lambda: type("M", (), {"connect": staticmethod(
                                lambda url, autocommit: seen.update(url=url) or object())}))
        database.connect()
        assert expected in seen["url"], stored
        assert "&&" not in seen["url"], stored
        assert "?&" not in seen["url"], stored


@pytest.mark.parametrize("hosted", ["0", "1"])
def test_server_database_selection(hosted, tmp_path, monkeypatch):
    import subprocess
    import sys

    monkeypatch.setenv("HOSTED", hosted)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", "postgresql://example.invalid/research")
    subprocess.run([sys.executable, "-c", """
import config
from memory import database
assert database.using_postgres() == config.HOSTED
if not config.HOSTED:
    assert not config.DATABASE_URL
    conn = database.connect()
    assert not conn.postgres
    conn.close()
    assert config.SQLITE_PATH.exists()
"""], check=True)


def test_hosted_server_rejects_missing_database_url(tmp_path, monkeypatch):
    import subprocess
    import sys

    monkeypatch.setenv("HOSTED", "1")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", "")
    result = subprocess.run([sys.executable, "run_ui.py", "--no-browser"],
                            capture_output=True, text=True, timeout=10)
    assert result.returncode != 0
    assert "requires a PostgreSQL DATABASE_URL" in result.stderr
