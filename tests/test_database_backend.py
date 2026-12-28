from pathlib import Path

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
