"""Verified SQLite online backup; never export feedback or contact a provider.

Execution creates a NEW private destination file and requires operator approval
for live use. The source is opened read-only; committed WAL data is included.
"""

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3


_TABLES = {"chatbot_feedback", "chatbot_feedback_outbox", "chatbot_trace_links"}


def _inventory(db):
    schema = db.execute(
        "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name"
    ).fetchall()
    tables = {
        r[1] for r in schema if r[0] == "table" and not r[1].startswith("sqlite_")
    }
    if not _TABLES.issubset(tables):
        raise ValueError("Feedback schema is incomplete")
    result = {}
    for name in sorted(tables):
        quoted = '"' + name.replace('"', '""') + '"'
        # rowid is significant for the outbox's per-span FIFO order.
        rows = db.execute(f"SELECT rowid,* FROM {quoted} ORDER BY rowid").fetchall()
        digest = hashlib.sha256(json.dumps(rows, default=str).encode()).hexdigest()
        result[name] = {"rows": len(rows), "sha256": digest}
    return schema, result


def backup_feedback(source, destination):
    source = Path(source).resolve(strict=True)
    destination = Path(destination).absolute()
    if destination.resolve() == source:
        raise ValueError("Backup must use a different new file")
    # Caller provisions the private directory; never create or relocate live storage.
    parent = destination.parent.resolve(strict=True)
    if parent.stat().st_mode & 0o077:
        raise ValueError("Backup directory must be private (mode 0700)")
    destination = parent / destination.name
    created = False
    try:
        with closing(
            sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=5)
        ) as src:
            src.execute("PRAGMA query_only=ON")
            src.execute("BEGIN")
            expected_schema, expected = _inventory(src)  # Pin one read snapshot.
            fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
            created = True
            with closing(sqlite3.connect(destination)) as dst:
                src.backup(dst, pages=128)
            # Reopen the artifact independently, not just the backup connection.
            with closing(
                sqlite3.connect(destination.as_uri() + "?mode=ro", uri=True)
            ) as check:
                check.execute("PRAGMA query_only=ON")
                if check.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise ValueError("Backup integrity verification failed")
                actual_schema, actual = _inventory(check)
                if actual_schema != expected_schema or actual != expected:
                    raise ValueError("Backup snapshot verification failed")
            src.rollback()
        with destination.open("rb") as artifact:
            os.fsync(artifact.fileno())
        directory_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
        return {"integrity": "ok", "schema_matches": True, "tables": expected}
    except Exception:
        if created:
            destination.unlink(missing_ok=True)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = backup_feedback(args.source, args.destination)
    except (OSError, sqlite3.Error, ValueError):
        # Paths, SQL exceptions and feedback content are not diagnostic output.
        parser.exit(1, "Feedback backup failed; source was not modified.\n")
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
