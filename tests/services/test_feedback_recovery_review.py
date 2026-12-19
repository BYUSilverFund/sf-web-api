"""Offline recovery review preserves both synthetic snapshots and exports no data."""

import hashlib
import json
from pathlib import Path
import sqlite3

import pytest

from app.services.chatbot_feedback import SCHEMA
from app.services.feedback_delivery import SCHEMAS
from scripts.review_feedback_recovery import (
    main,
    read_snapshot,
    review_snapshots,
    ReviewError,
)


def snapshot(
    path,
    identities,
    *,
    state="delivered",
    comment="PRIVATE_NOTE_SENTINEL",
    shared_span=False,
    same_submission=False,
    extra_links=0,
):
    with sqlite3.connect(path) as db:
        db.execute(SCHEMA)
        for sql in SCHEMAS:
            db.execute(sql)
        for identity in identities:
            request = "shared-request" if shared_span else "request-" + identity
            submission = (
                "shared-submission" if same_submission else "submission-" + identity
            )
            span = (
                "a" * 16
                if shared_span
                else hashlib.sha256(identity.encode()).hexdigest()[:16]
            )
            trace = (
                "b" * 32
                if shared_span
                else hashlib.sha256(request.encode()).hexdigest()[:32]
            )
            payload = json.dumps(
                {
                    "requestId": request,
                    "submissionId": submission,
                    "kind": "flag",
                    "comment": comment,
                }
            )
            db.execute(
                "INSERT INTO chatbot_feedback VALUES (?, 'owner', ?, ?, 'flag', ?, ?, '2026-12-19', 'unreviewed')",
                (
                    identity,
                    submission,
                    request,
                    payload,
                    hashlib.sha256(payload.encode()).hexdigest(),
                ),
            )
            db.execute(
                "INSERT OR IGNORE INTO chatbot_trace_links VALUES (?, 'owner', ?, ?, 'grad', 'target', 1)",
                (request, trace, span),
            )
            outbox = json.dumps(
                {
                    "feedback_id": identity,
                    "request_id": request,
                    "trace_id": trace,
                    "span_id": span,
                    "fund": "grad",
                    "kind": "flag",
                    "comment": comment,
                }
            )
            db.execute(
                "INSERT INTO chatbot_feedback_outbox VALUES (?, 'target', ?, ?, ?, 7, 1000, 0, NULL, ?, ?)",
                (
                    identity,
                    span,
                    outbox,
                    state,
                    2000 if state == "delivered" else None,
                    "http_422" if state == "pending" else None,
                ),
            )
        for number in range(extra_links):
            db.execute(
                "INSERT INTO chatbot_trace_links VALUES (?, 'owner', 'trace', 'span', 'grad', 'target', 1)",
                (path.stem + "-unrated-" + str(number),),
            )
    return path


def unchanged(paths):
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def test_disjoint_old_and_current_records_are_all_retained_in_review(tmp_path):
    old = snapshot(tmp_path / "old.sqlite3", ["PRIVATE_OLD_ID"], extra_links=3)
    current = snapshot(
        tmp_path / "current.sqlite3",
        ["PRIVATE_NEW_1", "PRIVATE_NEW_2", "PRIVATE_NEW_3"],
        extra_links=3,
    )
    before = unchanged([old, current])
    result = review_snapshots(old, current)
    assert result["ready_for_separately_authorized_recovery"] is True
    assert result["database_writes"] == result["network_calls"] == 0
    assert result["identities"]["chatbot_feedback"] == {
        "baseline_only": 1,
        "current_only": 3,
        "identical_ids": 0,
        "conflicting_ids": 0,
        "distinct_ids": 4,
    }
    assert result["identities"]["chatbot_trace_links"]["distinct_ids"] == 10
    assert result["outbox_states"] == {
        "baseline": {"delivered": 1},
        "current": {"delivered": 3},
    }
    assert unchanged([old, current]) == before
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "current.sqlite3",
        "old.sqlite3",
    ]
    raw = json.dumps(result)
    assert "PRIVATE" not in raw and "request-" not in raw and "submission-" not in raw


def test_identical_duplicate_rows_are_not_counted_twice(tmp_path):
    old = snapshot(tmp_path / "old.sqlite3", ["same"])
    current = snapshot(tmp_path / "current.sqlite3", ["same", "new"])
    result = review_snapshots(old, current)
    assert not result["blockers"]
    for table in ["chatbot_feedback", "chatbot_feedback_outbox"]:
        assert result["identities"][table]["identical_ids"] == 1
        assert result["identities"][table]["distinct_ids"] == 2


def test_conflicting_duplicate_identity_refuses_automatic_recovery(tmp_path):
    old = snapshot(tmp_path / "old.sqlite3", ["same"])
    current = snapshot(
        tmp_path / "current.sqlite3", ["same"], comment="DIFFERENT_PRIVATE_NOTE"
    )
    result = review_snapshots(old, current)
    assert result["ready_for_separately_authorized_recovery"] is False
    assert "chatbot_feedback_identity_conflict" in result["blockers"]
    assert result["identities"]["chatbot_feedback"]["conflicting_ids"] == 1
    assert "PRIVATE" not in json.dumps(result)


def test_schema_drift_blocks_review_even_with_matching_data(tmp_path):
    old = snapshot(tmp_path / "old.sqlite3", ["same"])
    current = snapshot(tmp_path / "current.sqlite3", ["same"])
    with sqlite3.connect(current) as db:
        db.execute("CREATE INDEX local_extra ON chatbot_feedback(created_at)")
    result = review_snapshots(old, current)
    assert result["schema_matches"] is False
    assert "schema_mismatch" in result["blockers"]


def test_cross_snapshot_submission_collision_is_not_silently_deduplicated(tmp_path):
    old = snapshot(tmp_path / "old.sqlite3", ["old"], same_submission=True)
    current = snapshot(tmp_path / "current.sqlite3", ["new"], same_submission=True)
    assert "submission_identity_conflict" in review_snapshots(old, current)["blockers"]


@pytest.mark.parametrize(
    "change,blocker",
    [
        ("DELETE FROM chatbot_trace_links", "outbox_correlation_missing"),
        (
            "UPDATE chatbot_trace_links SET span_id='different'",
            "outbox_correlation_conflict",
        ),
        (
            "UPDATE chatbot_feedback_outbox SET lease_until=99999,lease_token='PRIVATE_LEASE'",
            "outbox_lease_requires_review",
        ),
        (
            "UPDATE chatbot_feedback SET payload_hash='wrong'",
            "feedback_payload_hash_mismatch",
        ),
        (
            "UPDATE chatbot_feedback_outbox SET state='PRIVATE_UNKNOWN'",
            "unknown_outbox_state",
        ),
    ],
)
def test_broken_correlation_hash_state_and_leases_require_review(
    tmp_path, change, blocker
):
    old = snapshot(tmp_path / "old.sqlite3", [])
    current = snapshot(tmp_path / "current.sqlite3", ["new"])
    with sqlite3.connect(current) as db:
        db.execute(change)
    before = unchanged([old, current])
    result = review_snapshots(old, current)
    assert blocker in result["blockers"]
    assert not result["ready_for_separately_authorized_recovery"]
    assert "PRIVATE" not in json.dumps(result)
    assert unchanged([old, current]) == before


def test_pending_fifo_cannot_be_reversed_or_guessed(tmp_path):
    old = snapshot(
        tmp_path / "old.sqlite3", ["a", "b"], state="pending", shared_span=True
    )
    current = snapshot(
        tmp_path / "current.sqlite3", ["b", "a"], state="pending", shared_span=True
    )
    result = review_snapshots(old, current)
    assert result["pending_fifo_groups_requiring_review"] == 1
    assert "pending_fifo_requires_review" in result["blockers"]
    # Retry counters, backoff and states have not been reset by the comparison.
    for path in [old, current]:
        with sqlite3.connect(path) as db:
            assert db.execute(
                "SELECT DISTINCT attempts,next_attempt_at,state,last_error FROM chatbot_feedback_outbox"
            ).fetchall() == [(7, 1000.0, "pending", "http_422")]


def test_live_wal_or_journal_inputs_are_refused_without_modification(tmp_path):
    path = snapshot(tmp_path / "source.sqlite3", ["one"])
    sidecar = Path(str(path) + "-wal")
    sidecar.write_bytes(b"PRIVATE_SIDECAR")
    before = unchanged([path, sidecar])
    with pytest.raises(ReviewError, match="self_contained_snapshot_required"):
        read_snapshot(path)
    assert unchanged([path, sidecar]) == before


def test_cli_never_prints_private_payloads_or_error_values(tmp_path, capsys):
    old = snapshot(tmp_path / "old.sqlite3", ["PRIVATE_ID"])
    current = snapshot(tmp_path / "current.sqlite3", ["PRIVATE_OTHER_ID"])
    assert (
        main(["--baseline-snapshot", str(old), "--current-snapshot", str(current)]) == 0
    )
    output = capsys.readouterr()
    assert "PRIVATE" not in output.out + output.err
    assert str(tmp_path) not in output.out + output.err
    with sqlite3.connect(current) as db:
        db.execute(
            "UPDATE chatbot_feedback_outbox SET payload_json='PRIVATE_MALFORMED_JSON'"
        )
    assert (
        main(["--baseline-snapshot", str(old), "--current-snapshot", str(current)]) == 2
    )
    output = capsys.readouterr()
    assert "PRIVATE" not in output.out + output.err
    assert "snapshot_review_failed" in output.out


def test_missing_snapshot_is_not_created(tmp_path, capsys):
    missing = tmp_path / "PRIVATE_MISSING.sqlite3"
    assert (
        main(["--baseline-snapshot", str(missing), "--current-snapshot", str(missing)])
        == 2
    )
    assert not missing.exists()
    assert "PRIVATE" not in capsys.readouterr().out
