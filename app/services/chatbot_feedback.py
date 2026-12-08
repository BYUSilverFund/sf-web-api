"""Explicit user feedback in a separate, opt-in local SQLite review store.

Never uses the portfolio database. Client-reported snapshots are investigation
candidates, not authenticated server transcripts or verified financial facts.
"""

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from uuid import uuid4

from app.services.feedback_delivery import enqueue, reporter_key, schemas


class FeedbackUnavailable(RuntimeError):
    pass


class FeedbackConflict(ValueError):
    pass


class FeedbackNotFound(LookupError):
    pass


SCHEMA = """
CREATE TABLE IF NOT EXISTS chatbot_feedback (
    feedback_id TEXT PRIMARY KEY,
    reporter_key TEXT NOT NULL,
    submission_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('thumbs_up', 'thumbs_down', 'flag')),
    payload_json TEXT NOT NULL,
    payload_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    review_status TEXT NOT NULL DEFAULT 'unreviewed',
    UNIQUE (reporter_key, submission_id)
)
"""


def save_feedback(payload, *, subject, issuer):
    configured = os.getenv("CHATBOT_FEEDBACK_DB_PATH", "")
    path = Path(configured)
    if not configured or not path.is_absolute():
        raise FeedbackUnavailable("Feedback storage is not configured")
    serialized = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    digest = hashlib.sha256(serialized.encode()).hexdigest()
    reporter = reporter_key(subject, issuer)
    feedback_id = str(uuid4())
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=5)) as connection, connection:
            path.chmod(0o600)
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(SCHEMA)
            definition = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'chatbot_feedback'"
            ).fetchone()[0]
            if "'thumbs_up'" not in definition:
                # Transactional local schema upgrade retains every existing report
                # and its original IDs, timestamps, hash and review status.
                connection.execute(
                    SCHEMA.replace(
                        "CREATE TABLE IF NOT EXISTS chatbot_feedback",
                        "CREATE TABLE chatbot_feedback_v2",
                    )
                )
                connection.execute(
                    "INSERT INTO chatbot_feedback_v2 SELECT feedback_id, reporter_key, submission_id, request_id, kind, payload_json, payload_hash, created_at, review_status FROM chatbot_feedback"
                )
                connection.execute("DROP TABLE chatbot_feedback")
                connection.execute(
                    "ALTER TABLE chatbot_feedback_v2 RENAME TO chatbot_feedback"
                )
            connection.execute(
                """INSERT INTO chatbot_feedback
                (feedback_id, reporter_key, submission_id, request_id, kind,
                 payload_json, payload_hash, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (reporter_key, submission_id) DO NOTHING""",
                (
                    feedback_id,
                    reporter,
                    payload["submissionId"],
                    payload["requestId"],
                    payload["kind"],
                    serialized,
                    digest,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            row = connection.execute(
                "SELECT feedback_id, payload_hash FROM chatbot_feedback WHERE reporter_key = ? AND submission_id = ?",
                (reporter, payload["submissionId"]),
            ).fetchone()
            if row[1] != digest:
                raise FeedbackConflict(
                    "Submission ID was already used for different feedback"
                )
            enqueue(connection, payload, row[0], reporter)
            return {
                "feedbackId": row[0],
                "status": "saved",
                "reviewStatus": "unreviewed",
                "snapshotOrigin": "client_reported",
            }
    except (sqlite3.Error, OSError) as exc:
        # Do not log private questions, answers, paths, tokens or DB errors.
        raise FeedbackUnavailable("Feedback storage is unavailable") from exc


def remove_rating(feedback_id, *, subject, issuer):
    """Withdraw only the caller's rating, retaining the original audit snapshot.

    Flags are independent. Repeated withdrawals are idempotent. Already exported
    annotations remain historical records; pending exports are cancelled locally.
    """
    configured = os.getenv("CHATBOT_FEEDBACK_DB_PATH", "")
    path = Path(configured)
    if not configured or not path.is_absolute():
        raise FeedbackUnavailable("Feedback storage is not configured")
    if not path.is_file():
        raise FeedbackNotFound("Rating not found")
    try:
        with closing(sqlite3.connect(path, timeout=5)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT kind, review_status FROM chatbot_feedback "
                "WHERE feedback_id=? AND reporter_key=?",
                (feedback_id, reporter_key(subject, issuer)),
            ).fetchone()
            if row is None or row[0] not in {"thumbs_up", "thumbs_down"}:
                raise FeedbackNotFound("Rating not found")
            connection.execute(
                "UPDATE chatbot_feedback SET review_status='withdrawn' WHERE feedback_id=?",
                (feedback_id,),
            )
            schemas(connection)
            connection.execute(
                "UPDATE chatbot_feedback_outbox SET state='cancelled', lease_token=NULL, lease_until=0 "
                "WHERE feedback_id=? AND state='pending'",
                (feedback_id,),
            )
        return {"feedbackId": feedback_id, "status": "removed"}
    except (sqlite3.Error, OSError) as exc:
        raise FeedbackUnavailable("Feedback storage is unavailable") from exc
