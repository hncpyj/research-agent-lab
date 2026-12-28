"""
research_artifacts holds the gate history, and was the only child of
research_sessions whose session_id carried no foreign key, so deleting a
session left its artifacts behind (found 2026-12-28, 191 rows in the live
database).
"""
import sqlite3

import pytest

from memory.note_db import NoteDB

_OLD_TABLE = """
CREATE TABLE research_artifacts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT NOT NULL,
    stage       TEXT NOT NULL,
    version     INTEGER NOT NULL,
    status      TEXT NOT NULL,
    content     TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    approved    INTEGER NOT NULL DEFAULT 0,
    note        TEXT,
    created_at  TEXT NOT NULL
)
"""


def _foreign_keys(path):
    con = sqlite3.connect(path)
    try:
        return con.execute("PRAGMA foreign_key_list(research_artifacts)").fetchall()
    finally:
        con.close()


def _old_database(path, rows):
    """A database as it was before the key existed, with `rows` artifacts."""
    NoteDB(path)
    con = sqlite3.connect(path)
    con.execute("DROP TABLE research_artifacts")
    con.execute(_OLD_TABLE)
    con.executemany(
        "INSERT INTO research_artifacts (id, session_id, stage, version, status, content,"
        " content_hash, approved, note, created_at) VALUES (?, ?, 'plan', 1, 'passed', '{}',"
        " 'h', 0, '', '2026-01-01')",
        [(i, sid) for i, sid in rows])
    con.commit()
    con.close()


def test_a_database_without_the_key_gains_it_and_keeps_every_row(tmp_path):
    path = tmp_path / "research.db"
    sid = NoteDB(path).create_session("topic")
    _old_database(path, [(7, sid), (8, sid)])
    assert _foreign_keys(path) == []

    NoteDB(path)          # opening the database runs the migration

    keys = _foreign_keys(path)
    assert [(k[2], k[3], k[4]) for k in keys] == [("research_sessions", "session_id", "session_id")]
    con = sqlite3.connect(path)
    assert con.execute("SELECT id, session_id FROM research_artifacts ORDER BY id").fetchall() \
        == [(7, sid), (8, sid)]
    assert con.execute("PRAGMA foreign_key_check(research_artifacts)").fetchall() == []
    con.close()


def test_the_key_is_enforced_once_added(tmp_path):
    path = tmp_path / "research.db"
    db = NoteDB(path)
    with pytest.raises(sqlite3.IntegrityError):
        db.save_artifact("no-such-session", "plan", {"x": 1}, "passed")


def test_orphans_are_reported_and_kept_rather_than_deleted(tmp_path, caplog):
    """Dropping someone's gate history to satisfy a constraint is not a
    migration's decision to make."""
    path = tmp_path / "research.db"
    sid = NoteDB(path).create_session("topic")
    _old_database(path, [(7, sid), (8, "deleted-session")])

    NoteDB(path)

    assert _foreign_keys(path) == []          # key withheld
    con = sqlite3.connect(path)
    assert con.execute("SELECT COUNT(*) FROM research_artifacts").fetchone()[0] == 2
    con.close()


def test_a_fresh_database_has_the_key_without_any_migration(tmp_path):
    """Negative control: new databases get it from CREATE TABLE."""
    path = tmp_path / "research.db"
    NoteDB(path)
    assert len(_foreign_keys(path)) == 1


def test_adding_the_key_twice_is_a_no_op(tmp_path):
    path = tmp_path / "research.db"
    sid = NoteDB(path).create_session("topic")
    NoteDB(path).save_artifact(sid, "plan", {"x": 1}, "passed")
    NoteDB(path)
    NoteDB(path)
    assert len(_foreign_keys(path)) == 1
    con = sqlite3.connect(path)
    assert con.execute("SELECT COUNT(*) FROM research_artifacts").fetchone()[0] == 1
    con.close()
