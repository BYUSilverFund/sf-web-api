"""Feedback is authenticated, bounded, durable and separate from financial DBs."""

import json
import sqlite3
from uuid import uuid4

import pytest

from app.auth import cognito_auth
from app.services.chatbot_feedback import save_feedback


def submission(**changes):
    data = {
        "submissionId": str(uuid4()),
        "requestId": str(uuid4()),
        "kind": "thumbs_down",
        "reason": "conflicting_targets",
        "question": "What is our target price for CELH?",
        "answer": "Synthetic incorrect answer",
        "fund": "grad",
        "sources": [
            {
                "citation": 1,
                "documentKey": "synthetic.pdf",
                "page": 2,
                "excerpt": "Synthetic target evidence",
            }
        ],
        "comment": "Synthetic review note",
    }
    return {**data, **changes}


@pytest.fixture
def local_feedback(test_client, monkeypatch, tmp_path, mocker):
    path = tmp_path / "private" / "feedback.sqlite3"
    test_client.headers["X-Forwarded-For"] = str(uuid4())
    monkeypatch.setenv("CHATBOT_FEEDBACK_DB_PATH", str(path))
    mocker.patch(
        "app.db.engine.connect",
        side_effect=AssertionError("No financial database access"),
    )
    test_client.app.dependency_overrides[cognito_auth] = lambda: {
        "sub": "reporter-one",
        "iss": "test-issuer",
    }
    try:
        yield path
    finally:
        test_client.app.dependency_overrides.pop(cognito_auth, None)


@pytest.mark.parametrize("kind", ["thumbs_up", "thumbs_down", "flag"])
def test_feedback_requires_authentication(test_client, tmp_path, monkeypatch, kind):
    path = tmp_path / "feedback.sqlite3"
    monkeypatch.setenv("CHATBOT_FEEDBACK_DB_PATH", str(path))
    assert (
        test_client.post("/chat/feedback", json=submission(kind=kind)).status_code
        == 401
    )
    assert not path.exists()


@pytest.mark.parametrize("kind", ["thumbs_up", "thumbs_down", "flag"])
def test_feedback_saves_exact_question_answer_scope_sources(
    test_client, local_feedback, kind
):
    payload = submission(kind=kind)
    response = test_client.post("/chat/feedback", json=payload)
    assert response.status_code == 200
    assert response.json()["snapshotOrigin"] == "client_reported"
    assert response.json()["reviewStatus"] == "unreviewed"
    with sqlite3.connect(local_feedback) as db:
        saved, review = db.execute(
            "SELECT payload_json, review_status FROM chatbot_feedback"
        ).fetchone()
    assert json.loads(saved) == payload
    assert review == "unreviewed"
    assert "reporter-one" not in saved and "Bearer" not in saved


def test_retries_are_idempotent_but_cannot_overwrite_report(
    test_client, local_feedback
):
    payload = submission()
    first = test_client.post("/chat/feedback", json=payload)
    second = test_client.post("/chat/feedback", json=payload)
    assert first.json()["feedbackId"] == second.json()["feedbackId"]
    assert (
        test_client.post(
            "/chat/feedback", json={**payload, "answer": "Changed answer"}
        ).status_code
        == 409
    )
    with sqlite3.connect(local_feedback) as db:
        assert db.execute("SELECT count(*) FROM chatbot_feedback").fetchone()[0] == 1


def test_submitter_identity_is_server_owned(test_client, local_feedback):
    payload = submission()
    assert (
        test_client.post(
            "/chat/feedback", json={**payload, "reporter": "other-user"}
        ).status_code
        == 422
    )
    one = test_client.post("/chat/feedback", json=payload)
    test_client.app.dependency_overrides[cognito_auth] = lambda: {
        "sub": "reporter-two",
        "iss": "test-issuer",
    }
    two = test_client.post("/chat/feedback", json=payload)
    assert one.json()["feedbackId"] != two.json()["feedbackId"]
    assert test_client.get("/chat/feedback").status_code == 405


@pytest.mark.parametrize(
    "changes",
    [
        {"question": " "},
        {"answer": ""},
        {"answer": "x" * 32001},
        {"requestId": "not-a-uuid"},
        {"kind": "invalid_rating"},
        {"fund": "bogus"},
        {"sources": [{}] * 33},
        {"reason": "unvalidated"},
    ],
)
def test_invalid_reports_are_not_saved(test_client, local_feedback, changes):
    assert (
        test_client.post("/chat/feedback", json=submission(**changes)).status_code
        == 422
    )
    assert not local_feedback.exists()


def test_feedback_all_funds_matches_chat_selector(test_client, local_feedback):
    assert (
        test_client.post(
            "/chat/feedback", json=submission(fund="All Funds")
        ).status_code
        == 200
    )
    with sqlite3.connect(local_feedback) as db:
        assert (
            json.loads(
                db.execute("SELECT payload_json FROM chatbot_feedback").fetchone()[0]
            )["fund"]
            is None
        )


def test_disabled_storage_does_not_claim_saved(
    test_client, local_feedback, monkeypatch
):
    monkeypatch.delenv("CHATBOT_FEEDBACK_DB_PATH")
    response = test_client.post("/chat/feedback", json=submission())
    assert response.status_code == 503
    assert "could not be saved" in response.json()["detail"]
    assert not local_feedback.exists()


def test_storage_failure_is_safe_and_not_logged(
    test_client, local_feedback, monkeypatch, tmp_path, caplog
):
    # Connecting to a directory fails without needing privileged permissions.
    monkeypatch.setenv("CHATBOT_FEEDBACK_DB_PATH", str(tmp_path))
    response = test_client.post(
        "/chat/feedback", json=submission(answer="PRIVATE ANSWER")
    )
    assert response.status_code == 503
    assert str(tmp_path) not in response.text
    assert "PRIVATE ANSWER" not in caplog.text


def test_source_snapshot_budget_enforced():
    from app.routers.chatbot import FeedbackRequest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        FeedbackRequest(**submission(sources=[{"excerpt": "x" * 60001}]))


def test_export_opens_readonly_and_marks_candidates_unreviewed(
    local_feedback, monkeypatch, tmp_path
):
    from scripts.export_chatbot_feedback import main

    save_feedback(submission(), subject="export-test", issuer="test")
    monkeypatch.chdir(tmp_path)
    output = tmp_path / ".local-chatbot" / "review.json"
    monkeypatch.setattr(
        "sys.argv", ["export", "--db", str(local_feedback), "--output", str(output)]
    )
    main()
    exported = json.loads(output.read_text())
    assert len(exported) == 1
    assert exported[0]["review_required"] is True
    assert exported[0]["expected_behavior"] is None
    assert exported[0]["snapshot_origin"] == "client_reported"
    assert "reporter_key" not in exported[0]


def test_positive_feedback_upgrades_old_store_without_losing_reports(local_feedback):
    from app.services.chatbot_feedback import SCHEMA

    local_feedback.parent.mkdir(parents=True, exist_ok=True)
    old_schema = SCHEMA.replace("'thumbs_up', ", "")
    with sqlite3.connect(local_feedback) as db:
        db.execute(old_schema)
        db.execute(
            "INSERT INTO chatbot_feedback VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "original-id",
                "reporter",
                "original-submission",
                "original-request",
                "flag",
                "{}",
                "original-hash",
                "2026-11-20",
                "reviewed",
            ),
        )
    result = save_feedback(
        submission(kind="thumbs_up"), subject="positive-test", issuer="test"
    )
    assert result["status"] == "saved"
    with sqlite3.connect(local_feedback) as db:
        assert db.execute(
            "SELECT feedback_id,payload_hash,review_status FROM chatbot_feedback WHERE feedback_id=?",
            ("original-id",),
        ).fetchone() == ("original-id", "original-hash", "reviewed")
        assert db.execute("SELECT count(*) FROM chatbot_feedback").fetchone()[0] == 2


@pytest.mark.parametrize("kind", ["thumbs_up", "thumbs_down"])
def test_remove_own_rating_is_persistent_idempotent_and_preserves_snapshot(
    test_client, local_feedback, kind
):
    payload = submission(kind=kind)
    feedback_id = test_client.post("/chat/feedback", json=payload).json()["feedbackId"]
    for _ in range(2):
        response = test_client.delete(f"/chat/feedback/{feedback_id}")
        assert response.status_code == 200
        assert response.json() == {"feedbackId": feedback_id, "status": "removed"}
    with sqlite3.connect(local_feedback) as db:
        snapshot, status = db.execute(
            "SELECT payload_json,review_status FROM chatbot_feedback WHERE feedback_id=?",
            (feedback_id,),
        ).fetchone()
    assert json.loads(snapshot) == payload
    assert status == "withdrawn"
    # Removing a rating does not prevent a new explicit choice.
    assert (
        test_client.post(
            "/chat/feedback", json=submission(kind="thumbs_up")
        ).status_code
        == 200
    )


def test_remove_rating_requires_authentication_and_cannot_remove_another_users_rating(
    test_client, local_feedback
):
    feedback_id = test_client.post("/chat/feedback", json=submission()).json()[
        "feedbackId"
    ]
    test_client.app.dependency_overrides.pop(cognito_auth)
    assert test_client.delete(f"/chat/feedback/{feedback_id}").status_code == 401
    test_client.app.dependency_overrides[cognito_auth] = lambda: {
        "sub": "other-reporter",
        "iss": "test-issuer",
    }
    assert test_client.delete(f"/chat/feedback/{feedback_id}").status_code == 404
    with sqlite3.connect(local_feedback) as db:
        assert (
            db.execute("SELECT review_status FROM chatbot_feedback").fetchone()[0]
            == "unreviewed"
        )


def test_remove_does_not_remove_flags_or_create_a_missing_store(
    test_client, local_feedback
):
    assert test_client.delete(f"/chat/feedback/{uuid4()}").status_code == 404
    assert not local_feedback.exists()
    feedback_id = test_client.post(
        "/chat/feedback", json=submission(kind="flag")
    ).json()["feedbackId"]
    assert test_client.delete(f"/chat/feedback/{feedback_id}").status_code == 404
    with sqlite3.connect(local_feedback) as db:
        assert (
            db.execute("SELECT review_status FROM chatbot_feedback").fetchone()[0]
            == "unreviewed"
        )


def test_removal_cancels_only_that_ratings_pending_export(test_client, local_feedback):
    feedback_id = test_client.post("/chat/feedback", json=submission()).json()[
        "feedbackId"
    ]
    with sqlite3.connect(local_feedback) as db:
        for identifier in (feedback_id, "unrelated"):
            db.execute(
                "INSERT INTO chatbot_feedback_outbox (feedback_id,target,span_id,payload_json,next_attempt_at) VALUES (?, 'target', 'span', '{}', 0)",
                (identifier,),
            )
    assert test_client.delete(f"/chat/feedback/{feedback_id}").status_code == 200
    with sqlite3.connect(local_feedback) as db:
        assert dict(
            db.execute("SELECT feedback_id,state FROM chatbot_feedback_outbox")
        ) == {feedback_id: "cancelled", "unrelated": "pending"}


def test_withdrawn_ratings_are_not_exported_as_review_candidates(
    test_client, local_feedback, monkeypatch, tmp_path
):
    from scripts.export_chatbot_feedback import main

    feedback_id = test_client.post("/chat/feedback", json=submission()).json()[
        "feedbackId"
    ]
    assert test_client.delete(f"/chat/feedback/{feedback_id}").status_code == 200
    monkeypatch.chdir(tmp_path)
    output = tmp_path / ".local-chatbot" / "review.json"
    monkeypatch.setattr(
        "sys.argv", ["export", "--db", str(local_feedback), "--output", str(output)]
    )
    main()
    assert json.loads(output.read_text()) == []


def test_feedback_removal_shares_feedback_rate_limits():
    from app.abuse_protection import AbuseProtectionMiddleware

    assert (
        AbuseProtectionMiddleware._route_group(f"/chat/feedback/{uuid4()}")
        == "feedback"
    )


@pytest.mark.parametrize("comment", ["Synthetic café note\nSecond line 🔎", "x" * 2000])
def test_flag_comment_survives_api_and_private_disk_storage(
    test_client, local_feedback, comment
):
    payload = submission(kind="flag", comment=comment)
    assert test_client.post("/chat/feedback", json=payload).status_code == 200
    with sqlite3.connect(local_feedback) as db:
        saved = json.loads(
            db.execute("SELECT payload_json FROM chatbot_feedback").fetchone()[0]
        )
    assert saved["comment"] == comment
    assert local_feedback.stat().st_mode & 0o777 == 0o600
    # No unauthorised public review endpoint may expose saved reports.
    assert test_client.get("/chat/feedback").status_code == 405
