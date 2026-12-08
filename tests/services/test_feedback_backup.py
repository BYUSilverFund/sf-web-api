"""Actual SQLite backup/restore tests, including uncheckpointed committed WAL."""

import json
import sqlite3
from unittest.mock import patch

import pytest

from app.services.chatbot_feedback import SCHEMA
from app.services.feedback_delivery import SCHEMAS
from scripts.backup_chatbot_feedback import backup_feedback


@pytest.fixture
def store(tmp_path):
    tmp_path.chmod(0o700)
    path = tmp_path / "source.sqlite3"
    db = sqlite3.connect(path)
    db.execute(SCHEMA)
    for sql in SCHEMAS:
        db.execute(sql)
    db.commit()
    yield path, db
    db.close()


def insert(db, number):
    db.execute(
        "INSERT INTO chatbot_feedback VALUES (?, 'owner', ?, ?, 'thumbs_down', ?, 'hash', '2026-12-08', 'unreviewed')",
        (
            f"feedback-{number}",
            f"submission-{number}",
            f"request-{number}",
            json.dumps({"comment": "PRIVATE"}),
        ),
    )
    db.execute(
        "INSERT INTO chatbot_trace_links VALUES (?, 'owner', 'trace', 'span', 'grad', 'target', 1)",
        (f"request-{number}",),
    )
    db.execute(
        "INSERT INTO chatbot_feedback_outbox VALUES (?, 'target', 'span', '{}', 'pending', 7, 1000, 1500, 'lease', NULL, 'http_422')",
        (f"feedback-{number}",),
    )
    db.commit()


def test_online_backup_includes_wal_and_preserves_fifo_and_retry_state(store, tmp_path):
    path, writer = store
    assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
    writer.execute("PRAGMA wal_autocheckpoint=0")
    insert(writer, 1)
    insert(writer, 2)
    wal = path.with_name(path.name + "-wal")
    assert wal.exists() and wal.stat().st_size > 0
    before = {
        name: writer.execute(f"SELECT rowid,* FROM {name} ORDER BY rowid").fetchall()
        for name in [
            "chatbot_feedback",
            "chatbot_feedback_outbox",
            "chatbot_trace_links",
        ]
    }
    destination = tmp_path / "backup.sqlite3"
    report = backup_feedback(path, destination)
    assert report["integrity"] == "ok" and report["schema_matches"]
    assert destination.stat().st_mode & 0o777 == 0o600
    assert "PRIVATE" not in repr(report)
    # Backup is self-contained: independent read-only open, no source connection.
    with sqlite3.connect(destination.as_uri() + "?mode=ro", uri=True) as check:
        for name, rows in before.items():
            assert (
                check.execute(f"SELECT rowid,* FROM {name} ORDER BY rowid").fetchall()
                == rows
            )
            assert (
                writer.execute(f"SELECT rowid,* FROM {name} ORDER BY rowid").fetchall()
                == rows
            )
    insert(writer, 3)
    with sqlite3.connect(destination) as check:
        assert check.execute("SELECT count(*) FROM chatbot_feedback").fetchone()[0] == 2
    assert writer.execute("SELECT count(*) FROM chatbot_feedback").fetchone()[0] == 3


def test_backup_refuses_overwrite_same_source_and_public_directory(store, tmp_path):
    path, writer = store
    insert(writer, 1)
    with pytest.raises(ValueError):
        backup_feedback(path, path)
    destination = tmp_path / "existing.sqlite3"
    destination.write_bytes(b"preserve existing backup")
    with pytest.raises(FileExistsError):
        backup_feedback(path, destination)
    assert destination.read_bytes() == b"preserve existing backup"
    public = tmp_path / "public"
    public.mkdir(mode=0o755)
    with pytest.raises(ValueError):
        backup_feedback(path, public / "backup.sqlite3")
    assert not (public / "backup.sqlite3").exists()


def test_backup_refuses_missing_source_without_creating_files(tmp_path):
    with pytest.raises(FileNotFoundError):
        backup_feedback(tmp_path / "absent.sqlite3", tmp_path / "backup.sqlite3")
    assert not list(tmp_path.iterdir())


def test_incomplete_or_failed_backup_does_not_leave_artifact(store, tmp_path):
    path, writer = store
    insert(writer, 1)
    destination = tmp_path / "failed.sqlite3"
    with patch(
        "scripts.backup_chatbot_feedback._inventory",
        side_effect=[([], {}), ([], {"different": True})],
    ):
        with pytest.raises(ValueError, match="verification failed"):
            backup_feedback(path, destination)
    assert not destination.exists()
    assert writer.execute("SELECT count(*) FROM chatbot_feedback").fetchone()[0] == 1
