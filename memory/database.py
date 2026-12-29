"""Database compatibility layer for PostgreSQL production and SQLite tests.

Application modules historically used sqlite3's DB-API directly.  This module
keeps that small API surface while routing connections through psycopg whenever
``DATABASE_URL`` is configured.  Explicit ``db_path`` arguments continue to
select SQLite, which keeps local tools and isolated tests lightweight.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from pathlib import Path
from typing import Any, Callable, Iterable

import config


CONNECT_TIMEOUT_S = 15


class DatabaseConfigurationError(RuntimeError):
    pass


def database_url() -> str:
    return str(getattr(config, "DATABASE_URL", "") or "").strip()


def using_postgres(db_path: Path | str | None = None) -> bool:
    return db_path is None and database_url().startswith(("postgresql://", "postgres://"))


_schema_lock = threading.Lock()
_initialized: dict[str, str] = {}


def ensure_schema(name: str, initialize: Callable[[], None], *, postgres: bool) -> None:
    """Run committed PostgreSQL setup once per schema and process.

    SQLite files can be replaced or restored in place, so keep checking them.
    Never cache a failed migration, a connection, or any account data.
    """
    if not postgres:
        initialize()
        return
    url = database_url()
    with _schema_lock:
        if _initialized.get(name) != url:
            initialize()
            _initialized[name] = url


def prepare_connection(conn: ConnectionAdapter,
                       initialize: Callable[[ConnectionAdapter], None]) -> ConnectionAdapter:
    """Initialize a module's tables before returning its open connection."""
    def setup():
        initialize(conn)
        conn.commit()

    try:
        ensure_schema(initialize.__module__, setup, postgres=conn.postgres)
    except Exception:
        conn.close()
        raise
    return conn


def _postgres_module():
    try:
        import psycopg
    except ImportError as exc:  # pragma: no cover - depends on deployment extras
        raise DatabaseConfigurationError(
            "DATABASE_URL points to PostgreSQL, but psycopg is not installed. "
            "Install dependencies from requirements.txt."
        ) from exc
    return psycopg


def operational_errors() -> tuple[type[BaseException], ...]:
    errors: list[type[BaseException]] = [sqlite3.OperationalError]
    try:
        errors.append(_postgres_module().OperationalError)
    except DatabaseConfigurationError:
        pass
    return tuple(errors)


def integrity_errors() -> tuple[type[BaseException], ...]:
    errors: list[type[BaseException]] = [sqlite3.IntegrityError]
    try:
        errors.append(_postgres_module().IntegrityError)
    except DatabaseConfigurationError:
        pass
    return tuple(errors)


class CompatRow(dict):
    """Mapping row that also supports sqlite3.Row-style integer indexing."""

    def __init__(self, columns: list[str], values: tuple[Any, ...]):
        super().__init__(zip(columns, values))
        self._values = values

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


class CursorAdapter:
    def __init__(self, cursor, postgres: bool):
        self._cursor = cursor
        self._postgres = postgres
        self._returned_row = None

    @property
    def rowcount(self):
        return self._cursor.rowcount

    @property
    def lastrowid(self):
        if not self._postgres:
            return self._cursor.lastrowid
        if self._returned_row is None:
            row = self._cursor.fetchone()
            self._returned_row = row[0] if row else None
        return self._returned_row

    def _wrap(self, row):
        if row is None or not self._postgres:
            return row
        columns = [item.name for item in self._cursor.description]
        return CompatRow(columns, row)

    def fetchone(self):
        return self._wrap(self._cursor.fetchone())

    def fetchall(self):
        return [self._wrap(row) for row in self._cursor.fetchall()]

    def __iter__(self):
        while True:
            row = self.fetchone()
            if row is None:
                return
            yield row


_QMARK = re.compile(r"\?")
_GROUP_CONCAT = re.compile(r"GROUP_CONCAT\s*\(([^()]*)\)", re.I)


class ConnectionAdapter:
    def __init__(self, connection, postgres: bool):
        self._connection = connection
        self.postgres = postgres

    @property
    def row_factory(self):
        return None

    @row_factory.setter
    def row_factory(self, value):
        # PostgreSQL rows are wrapped by CursorAdapter. sqlite3 callers may
        # still assign sqlite3.Row after connecting.
        if not self.postgres:
            self._connection.row_factory = value

    def _sql(self, sql: str) -> str:
        if not self.postgres:
            return sql
        stripped = sql.strip()
        upper = stripped.upper()
        if upper.startswith("PRAGMA JOURNAL_MODE") or upper.startswith("PRAGMA BUSY_TIMEOUT"):
            return "SELECT 1"
        if upper.startswith("PRAGMA FOREIGN_KEYS"):
            return "SELECT 1"
        if upper == "BEGIN IMMEDIATE":
            return "BEGIN"
        if upper.startswith("PRAGMA TABLE_INFO("):
            table = stripped[stripped.find("(") + 1:stripped.rfind(")")].strip("'\"")
            return (
                "SELECT ordinal_position - 1 AS cid, column_name AS name, "
                "data_type AS type, CASE WHEN is_nullable = 'NO' THEN 1 ELSE 0 END AS notnull, "
                "column_default AS dflt_value, 0 AS pk FROM information_schema.columns "
                f"WHERE table_schema = current_schema() AND table_name = '{table}' "
                "ORDER BY ordinal_position"
            )
        if "FROM SQLITE_MASTER" in upper:
            match = re.search(r"name\s*=\s*'([^']+)'", stripped, re.I)
            table = match.group(1) if match else ""
            return (
                "SELECT 1 FROM information_schema.tables "
                f"WHERE table_schema = current_schema() AND table_name = '{table}'"
            )
        sql = re.sub(r"INTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT", "BIGSERIAL PRIMARY KEY", sql,
                     flags=re.I)
        # SQLite's GROUP_CONCAT joins on "," by default; PostgreSQL has no such
        # function and STRING_AGG makes the separator explicit.
        sql = _GROUP_CONCAT.sub(lambda m: f"STRING_AGG({m.group(1)}, ',')", sql)
        sql = re.sub(r"\bINSERT\s+OR\s+IGNORE\s+INTO\b", "INSERT INTO", sql, flags=re.I)
        if "INSERT OR IGNORE" in upper and "ON CONFLICT" not in upper:
            sql = sql.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
        if upper.startswith("ALTER TABLE") and " ADD COLUMN " in upper and "IF NOT EXISTS" not in upper:
            sql = re.sub(r"\bADD\s+COLUMN\b", "ADD COLUMN IF NOT EXISTS", sql, count=1, flags=re.I)
        if upper.startswith("INSERT INTO DEGRADATIONS") or upper.startswith("INSERT INTO REPAIR_ATTEMPTS"):
            if "RETURNING" not in upper:
                sql = sql.rstrip().rstrip(";") + " RETURNING id"
        # A literal % in SQL — a LIKE pattern — is psycopg's placeholder
        # marker, so it has to be doubled. This runs BEFORE ? becomes %s, or
        # it would double the placeholders we just wrote. ConnectionAdapter
        # always passes a parameter tuple, so psycopg always undoubles them.
        sql = sql.replace("%", "%%")
        return _QMARK.sub("%s", sql)

    def execute(self, sql: str, parameters: Iterable[Any] | None = None):
        cursor = self._connection.cursor()
        cursor.execute(self._sql(sql), tuple(parameters or ()))
        return CursorAdapter(cursor, self.postgres)

    def executescript(self, script: str):
        if not self.postgres:
            return self._connection.executescript(script)
        for statement in script.split(";"):
            if statement.strip():
                self.execute(statement)

    def commit(self):
        self._connection.commit()

    def rollback(self):
        self._connection.rollback()

    def close(self):
        self._connection.close()

    def __enter__(self):
        self._connection.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb):
        return self._connection.__exit__(exc_type, exc, tb)


def connect(db_path: Path | str | None = None, *, autocommit: bool = False) -> ConnectionAdapter:
    if using_postgres(db_path):
        psycopg = _postgres_module()
        url = database_url()
        # Neon and other serverless Postgres suspend an idle compute, so the
        # first connection after a quiet spell has to wait for it to wake.
        # Without a timeout that wait is the OS default, minutes long.
        if "connect_timeout=" not in url:
            # A value pasted into a deployment dashboard can end in a stray "?"
            # or "&". Appending to that makes an empty query part, which the
            # driver rejects with an error that says nothing about the cause.
            url = url.rstrip("?&")
            url += ("&" if "?" in url else "?") + f"connect_timeout={CONNECT_TIMEOUT_S}"
        conn = psycopg.connect(url, autocommit=autocommit)
        return ConnectionAdapter(conn, True)

    path = Path(db_path) if db_path is not None else Path(config.SQLITE_PATH)
    conn = sqlite3.connect(path, timeout=30, isolation_level=None if autocommit else "")
    conn.row_factory = sqlite3.Row
    adapter = ConnectionAdapter(conn, False)
    adapter.execute("PRAGMA journal_mode=WAL")
    adapter.execute("PRAGMA busy_timeout=30000")
    adapter.execute("PRAGMA foreign_keys=ON")
    return adapter


def table_exists(conn: ConnectionAdapter, table: str) -> bool:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table):
        raise ValueError("invalid table name")
    if conn.postgres:
        row = conn.execute(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = current_schema() AND table_name = ?",
            (table,),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
        ).fetchone()
    return row is not None
