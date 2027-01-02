"""Copy the existing SQLite application database into PostgreSQL.

Usage:
    set HOSTED=1
    set DATABASE_URL=postgresql://user:password@host:5432/research
    python -m tools.migrate_to_postgres --source data/db/research.db

The source file is opened read-only and is never modified. Existing rows in
PostgreSQL are preserved; matching primary/unique keys are skipped.
"""

from __future__ import annotations

import argparse
import re
import sqlite3
from pathlib import Path

from memory import database


TABLES = (
    "research_sessions", "users", "projects", "papers", "canonical_papers",
    "paper_occurrences", "hypotheses", "experiment_code", "experiment_runs",
    "degradations", "research_artifacts", "api_usage_log", "provider_route_events",
    "user_api_keys", "user_api_credentials", "api_key_schema_migrations",
    "user_model_preferences", "account_tokens", "ui_tokens", "hosted_runs",
    "repair_attempts", "active_runs", "source_access", "user_identities",
)

SERIAL_TABLES = (
    "degradations", "research_artifacts", "api_usage_log",
    "provider_route_events", "repair_attempts",
)


def _identifier(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
        raise ValueError(f"unsafe SQL identifier: {value!r}")
    return value


def _initialize_target() -> None:
    # Each storage module owns part of the legacy schema. Opening its connection
    # creates that part before rows are copied.
    from memory.note_db import NoteDB
    from tools.cost_tracker import CostTracker
    from tools.rate_limit import RateLimiter
    from memory import (accounts, api_keys, model_preferences, oauth, paper_index,
                        projects, quota, repair_log, runs)
    from ui import access

    NoteDB()
    CostTracker()
    RateLimiter(min_interval=0, max_interval=0)
    for module in (accounts, api_keys, model_preferences, oauth, paper_index, projects,
                   quota, repair_log, runs, access):
        conn = module._connect()  # schema initialization is deliberately centralized here
        try:
            conn.commit()
        finally:
            conn.close()


def migrate(source_path: Path) -> dict[str, dict[str, int]]:
    if not database.using_postgres():
        raise database.DatabaseConfigurationError(
            "Set HOSTED=1 and DATABASE_URL to a postgresql:// URL before running this command."
        )
    source_path = source_path.resolve()
    if not source_path.is_file():
        raise FileNotFoundError(source_path)

    _initialize_target()
    source = sqlite3.connect(f"file:{source_path.as_posix()}?mode=ro", uri=True)
    source.row_factory = sqlite3.Row
    target = database.connect()
    report: dict[str, dict[str, int]] = {}
    try:
        source_tables = {row[0] for row in source.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )}
        for raw_table in TABLES:
            table = _identifier(raw_table)
            if table not in source_tables or not database.table_exists(target, table):
                continue
            rows = source.execute(f'SELECT * FROM "{table}"').fetchall()
            if not rows:
                report[table] = {"source": 0, "inserted": 0, "target": 0}
                continue
            columns = list(rows[0].keys())
            quoted = ", ".join(f'"{_identifier(column)}"' for column in columns)
            marks = ", ".join("?" for _ in columns)
            sql = f'INSERT INTO "{table}" ({quoted}) VALUES ({marks}) ON CONFLICT DO NOTHING'
            inserted = 0
            for row in rows:
                inserted += max(target.execute(sql, tuple(row)).rowcount, 0)
            target.commit()
            target_count = target.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            report[table] = {
                "source": len(rows), "inserted": inserted, "target": int(target_count)
            }

        for raw_table in SERIAL_TABLES:
            table = _identifier(raw_table)
            if database.table_exists(target, table):
                target.execute(
                    f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                    f"COALESCE(MAX(id), 1), MAX(id) IS NOT NULL) FROM \"{table}\""
                )
        target.commit()
    except Exception:
        target.rollback()
        raise
    finally:
        target.close()
        source.close()
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Copy the SQLite database to PostgreSQL")
    parser.add_argument("--source", type=Path, default=Path("data/db/research.db"))
    args = parser.parse_args()
    report = migrate(args.source)
    print("SQLite -> PostgreSQL migration report")
    for table, counts in report.items():
        print(f"  {table}: source={counts['source']} inserted={counts['inserted']} target={counts['target']}")
    mismatches = [name for name, counts in report.items() if counts["target"] < counts["source"]]
    if mismatches:
        raise SystemExit("Verification failed for: " + ", ".join(mismatches))


if __name__ == "__main__":
    main()
