"""Synthetic-only hosted tracing/annotation tests: no provider, AWS or financial I/O."""

from contextlib import closing
import json
import sqlite3
from unittest.mock import ANY, Mock
from urllib.error import HTTPError
from uuid import uuid4

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app import observability as obs
from app import telemetry_destination as config
from app.services import feedback_delivery as delivery
from app.services.chatbot_feedback import FeedbackConflict, save_feedback


@pytest.fixture
def hosted(monkeypatch, tmp_path, mocker):
    obs.shutdown()
    for name in [
        "CHATBOT_OBSERVABILITY_DESTINATION",
        "CHATBOT_HOSTED_TELEMETRY_ENABLED",
        "CHATBOT_FEEDBACK_EXPORT_ENABLED",
        "CHATBOT_FEEDBACK_EXPORT_COMMENTS_ENABLED",
        "ARIZE_PROJECT_ID",
        "ARIZE_COLLECTOR_ENDPOINT",
        "ARIZE_API_ENDPOINT",
        "ARIZE_SPACE_ID",
        "ARIZE_API_KEY",
        "PHOENIX_API_KEY",
    ]:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_ENVIRONMENT", "development")
    monkeypatch.setenv("CHATBOT_OBSERVABILITY_ENABLED", "true")
    monkeypatch.setenv("CHATBOT_OBSERVABILITY_DESTINATION", "arize_ax")
    monkeypatch.setenv("CHATBOT_HOSTED_TELEMETRY_ENABLED", "true")
    monkeypatch.setenv("CHATBOT_FEEDBACK_EXPORT_ENABLED", "true")
    monkeypatch.setenv("ARIZE_SPACE_ID", "synthetic-space")
    monkeypatch.setenv("ARIZE_API_KEY", "synthetic-private-key")
    monkeypatch.setenv("ARIZE_PROJECT_NAME", "silverfund-synthetic")
    monkeypatch.setenv("ARIZE_PROJECT_ID", "synthetic-project-id")
    monkeypatch.setenv(
        "CHATBOT_FEEDBACK_DB_PATH", str(tmp_path / "private" / "feedback.sqlite3")
    )
    mocker.patch.object(
        delivery, "Dispatcher"
    )  # unit tests never start a sender thread
    yield config.configured()
    obs.shutdown()


def payload(**changes):
    return {
        "submissionId": str(uuid4()),
        "requestId": str(uuid4()),
        "kind": "thumbs_up",
        "reason": "other",
        "fund": "grad",
        "question": "PRIVATE QUESTION",
        "answer": "PRIVATE ANSWER",
        "sources": [{"excerpt": "PRIVATE DOCUMENT"}],
        "comment": "PRIVATE COMMENT",
        **changes,
    }


def link(destination, data, *, subject="owner", issuer="issuer", span_id="b" * 16):
    delivery.record_link(
        data["requestId"], subject, issuer, "a" * 32, span_id, "quant", destination
    )


def rows(table="chatbot_feedback_outbox"):
    with closing(sqlite3.connect(delivery.storage_path())) as db:
        db.row_factory = sqlite3.Row
        return [dict(r) for r in db.execute(f"SELECT * FROM {table}")]


@pytest.mark.parametrize("name", ["ARIZE_API_KEY", "ARIZE_SPACE_ID"])
def test_missing_credentials_fail_closed(hosted, monkeypatch, name, caplog):
    monkeypatch.delenv(name)
    with pytest.raises(ValueError):
        config.configured()
    assert obs.initialize() is None
    assert "synthetic-private-key" not in caplog.text


@pytest.mark.parametrize(
    "changes",
    [
        {"APP_ENVIRONMENT": "production"},
        {"APP_ENVIRONMENT": "staging"},
        {"CHATBOT_HOSTED_TELEMETRY_ENABLED": "false"},
        {"ARIZE_API_KEY": "bad\r\nheader"},
        {"ARIZE_COLLECTOR_ENDPOINT": "http://otlp.arize.com/v1/traces"},
        {"ARIZE_COLLECTOR_ENDPOINT": "https://evil.example/v1/traces"},
        {"ARIZE_COLLECTOR_ENDPOINT": "https://secret@otlp.arize.com/v1/traces"},
        {"ARIZE_COLLECTOR_ENDPOINT": "https://otlp.arize.com/v1/traces?key=secret"},
        {"ARIZE_API_ENDPOINT": "https://evil.example"},
        {"CHATBOT_OBSERVABILITY_DESTINATION": "unknown"},
    ],
)
def test_invalid_or_unapproved_configuration(hosted, monkeypatch, changes):
    for k, v in changes.items():
        monkeypatch.setenv(k, v)
    with pytest.raises(ValueError):
        config.configured()
    assert obs.initialize() is None


@pytest.mark.parametrize(
    "name,value",
    [
        ("CHATBOT_OBSERVABILITY_ENABLED", "false"),
        ("CHATBOT_OBSERVABILITY_DESTINATION", "disabled"),
    ],
)
def test_disabled(hosted, monkeypatch, mocker, name, value):
    monkeypatch.setenv(name, value)
    factory = mocker.patch.object(obs, "OTLPSpanExporter")
    assert obs.initialize() is None
    factory.assert_not_called()
    assert delivery.deliver_due(hosted, sender=Mock()) == 0


def test_ax_http_headers_project_and_secret_repr(hosted, mocker):
    factory = mocker.patch.object(
        obs, "OTLPSpanExporter", return_value=InMemorySpanExporter()
    )
    provider = obs.initialize()
    factory.assert_called_once_with(
        endpoint="https://otlp.arize.com/v1/traces",
        headers={
            "arize-space-id": "synthetic-space",
            "arize-api-key": "synthetic-private-key",
        },
        timeout=2,
        session=ANY,
    )
    session = factory.call_args.kwargs["session"]
    assert session.max_redirects == 0 and session.trust_env is False
    assert (
        provider.resource.attributes["openinference.project.name"]
        == "silverfund-synthetic"
    )
    assert "synthetic-private-key" not in repr(hosted)
    assert "synthetic-private-key" not in hosted.target


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://app.phoenix.arize.com/s/test-space",
        "https://app.phoenix.arize.com/s/test-space/v1/traces",
    ],
)
def test_phoenix_cloud_space_path_and_bearer(hosted, monkeypatch, endpoint):
    monkeypatch.setenv("CHATBOT_OBSERVABILITY_DESTINATION", "phoenix_cloud")
    monkeypatch.setenv("PHOENIX_COLLECTOR_ENDPOINT", endpoint)
    monkeypatch.setenv("PHOENIX_API_KEY", "phoenix-test-key")
    cfg = config.configured()
    assert cfg.endpoint == "https://app.phoenix.arize.com/s/test-space/v1/traces"
    assert cfg.headers == {"Authorization": "Bearer phoenix-test-key"}


def test_phoenix_cloud_requires_space_endpoint(hosted, monkeypatch):
    monkeypatch.setenv("CHATBOT_OBSERVABILITY_DESTINATION", "phoenix_cloud")
    monkeypatch.setenv("PHOENIX_API_KEY", "test-key")
    monkeypatch.setenv("PHOENIX_COLLECTOR_ENDPOINT", "https://app.phoenix.arize.com")
    with pytest.raises(ValueError):
        config.configured()


def test_local_phoenix_backwards_compatibility(hosted, monkeypatch):
    monkeypatch.delenv("CHATBOT_OBSERVABILITY_DESTINATION")
    monkeypatch.setenv("CHATBOT_HOSTED_TELEMETRY_ENABLED", "false")
    monkeypatch.setenv("PHOENIX_API_KEY", "local-key")
    monkeypatch.setenv("PHOENIX_COLLECTOR_ENDPOINT", "http://localhost:6006")
    cfg = config.configured()
    assert cfg.kind == "local_phoenix"
    assert cfg.endpoint == "http://localhost:6006/v1/traces"


def test_server_owned_root_correlation_and_hosted_content_block(hosted, monkeypatch):
    monkeypatch.setenv("CHATBOT_TRACE_CONTENT_ENABLED", "true")
    exporter = InMemorySpanExporter()
    provider = obs.initialize(exporter=exporter)
    data = payload()

    @obs.traced("child-tool", "TOOL")
    def tool():
        return "PRIVATE DATABASE RESULT"

    @obs.traced("chatbot.request", "CHAIN")
    def stream(question, request_id, fund):
        obs.request_metadata(request_id)
        tool()
        yield 'event: delta\ndata: {"text":"PRIVATE ANSWER"}\n\n'
        yield "event: done\ndata: {}\n\n"

    iterator = obs.with_feedback_identity(
        stream(data["question"], data["requestId"], "quant"), "owner", "issuer"
    )
    assert len(list(iterator)) == 2
    assert provider.force_flush()
    root = next(s for s in exporter.get_finished_spans() if s.name == "chatbot.request")
    child = next(s for s in exporter.get_finished_spans() if s.name == "child-tool")
    recorded = rows("chatbot_trace_links")[0]
    assert recorded["trace_id"] == f"{root.context.trace_id:032x}"
    assert recorded["span_id"] == f"{root.context.span_id:016x}"
    assert child.parent.span_id == root.context.span_id
    assert child.context.trace_id == root.context.trace_id
    assert recorded["fund"] == "quant"
    assert "PRIVATE" not in repr(
        [(s.attributes, s.events) for s in exporter.get_finished_spans()]
    )
    assert (
        "input.value" not in root.attributes and "output.value" not in root.attributes
    )
    assert "owner" not in recorded.values()


@pytest.mark.parametrize("kind", ["thumbs_up", "thumbs_down", "flag"])
def test_local_atomic_save_and_metadata_only_outbox(hosted, kind):
    data = payload(kind=kind)
    link(hosted, data)
    result = save_feedback(data, subject="owner", issuer="issuer")
    assert result == {
        "feedbackId": result["feedbackId"],
        "status": "saved",
        "reviewStatus": "unreviewed",
        "snapshotOrigin": "client_reported",
    }
    assert len(rows("chatbot_feedback")) == 1
    outbox = rows()[0]
    exported = json.loads(outbox["payload_json"])
    assert exported["fund"] == "quant"  # canonical server scope, not client snapshot
    assert exported["kind"] == kind
    assert "PRIVATE" not in repr(outbox)
    assert "synthetic-private-key" not in repr(outbox)
    assert outbox["state"] == "pending" and outbox["attempts"] == 0


@pytest.mark.parametrize(
    "kind,label",
    [
        ("thumbs_up", "thumbs_up"),
        ("thumbs_down", "thumbs_down"),
        ("flag", "flagged"),
    ],
)
def test_native_ax_annotation_and_acknowledgment(hosted, mocker, kind, label):
    data = payload(kind=kind)
    link(hosted, data)
    save_feedback(data, subject="owner", issuer="issuer")
    post = mocker.patch.object(delivery, "_post", return_value=(202, b""))
    assert delivery.deliver_due(hosted) == 1
    url, key, body = post.call_args.args
    assert url == "https://api.arize.com/v2/spans/annotate"
    assert key == "synthetic-private-key"
    assert body["project_id"] == "synthetic-project-id"
    # Reviewed against Arize v2 spec.yaml on 2026-12-08: optional lookup
    # timestamps omitted; no Phoenix envelope or client-supplied trace ID.
    assert set(body) == {"project_id", "granularity", "annotations"}
    assert body["granularity"] == "SPAN"
    assert len(body["annotations"]) == 1
    record = body["annotations"][0]
    assert set(record) == {"record_id", "values"}
    assert len(record["values"]) == 2
    assert set(record["values"][1]) == {"name", "text"}
    assert record["values"][1]["name"] == "silverfund_context"
    assert record["record_id"] == "b" * 16
    assert record["values"][0] == {
        "name": "silverfund_flag" if kind == "flag" else "silverfund_rating",
        "label": label,
    }
    assert "score" not in record["values"][0]
    context = json.loads(record["values"][1]["text"])
    assert context["request_id"] == data["requestId"]
    assert context["trace_id"] == "a" * 32
    assert rows()[0]["delivered_at"] is not None
    assert delivery.deliver_due(hosted) == 0
    assert post.call_count == 1


@pytest.mark.parametrize(
    "kind,score,label",
    [
        ("thumbs_up", 1, "thumbs_up"),
        ("thumbs_down", 0, "thumbs_down"),
        ("flag", 1, "flagged"),
    ],
)
def test_native_phoenix_annotations_have_identifier_and_ack(
    hosted, monkeypatch, mocker, kind, score, label
):
    monkeypatch.setenv("CHATBOT_OBSERVABILITY_DESTINATION", "phoenix_cloud")
    monkeypatch.setenv(
        "PHOENIX_COLLECTOR_ENDPOINT", "https://app.phoenix.arize.com/s/synthetic"
    )
    monkeypatch.setenv("PHOENIX_API_KEY", "phoenix-key")
    cfg = config.configured()
    data = payload(kind=kind)
    link(cfg, data)
    result = save_feedback(data, subject="owner", issuer="issuer")
    post = mocker.patch.object(
        delivery, "_post", return_value=(200, b'{"data":[{"id":"native-id"}]}')
    )
    assert delivery.deliver_due(cfg) == 1
    url, _, body = post.call_args.args
    assert (
        url == "https://app.phoenix.arize.com/s/synthetic/v1/span_annotations?sync=true"
    )
    annotation = body["data"][0]
    assert annotation["identifier"] == result["feedbackId"]
    assert annotation["annotator_kind"] == "HUMAN"
    assert annotation["span_id"] == "b" * 16
    assert annotation["result"]["score"] == score
    assert annotation["result"]["label"] == label


def test_flag_comments_opt_in_and_redacted(hosted, monkeypatch, mocker):
    monkeypatch.setenv("CHATBOT_FEEDBACK_EXPORT_COMMENTS_ENABLED", "true")
    data = payload(
        kind="flag",
        comment="Please review. Bearer PRIVATEJWT and synthetic-private-key",
    )
    link(hosted, data)
    save_feedback(data, subject="owner", issuer="issuer")
    pending = rows()[0]["payload_json"]
    assert "Please review" in pending
    assert "PRIVATEJWT" not in pending and "synthetic-private-key" not in pending
    post = mocker.patch.object(delivery, "_post", return_value=(202, b""))
    monkeypatch.setenv("CHATBOT_FEEDBACK_EXPORT_COMMENTS_ENABLED", "false")
    assert delivery.deliver_due(hosted) == 1
    assert "Please review" not in repr(post.call_args)


@pytest.mark.parametrize("status", [200, 401, 403, 404, 429, 500])
def test_no_false_ax_ack_and_durable_retry(hosted, mocker, status, caplog):
    data = payload()
    link(hosted, data)
    save_feedback(data, subject="owner", issuer="issuer")
    post = mocker.patch.object(
        delivery, "_post", return_value=(status, b"PRIVATE PROVIDER ERROR")
    )
    assert delivery.deliver_due(hosted, now=10**10) == 0
    assert rows()[0]["state"] == "pending"
    assert rows()[0]["attempts"] == 1 and rows()[0]["delivered_at"] is None
    assert delivery.deliver_due(hosted, now=10**10 + 1) == 0
    assert post.call_count == 1
    post.return_value = (202, b"")
    assert delivery.deliver_due(hosted, now=10**10 + 6) == 1
    assert rows()[0]["attempts"] == 2
    assert "PRIVATE" not in caplog.text


def test_transport_outage_retains_feedback_and_logs_no_private_diagnostics(
    hosted, caplog
):
    data = payload()
    link(hosted, data)
    save_feedback(data, subject="owner", issuer="issuer")
    sender = Mock(side_effect=RuntimeError("PRIVATE QUESTION synthetic-private-key"))
    assert delivery.deliver_due(hosted, sender=sender) == 0
    assert rows()[0]["last_error"] == "delivery_error"
    assert len(rows("chatbot_feedback")) == 1
    assert "PRIVATE" not in caplog.text and "synthetic-private-key" not in caplog.text


def test_no_export_for_untraced_or_other_users_requests(hosted):
    data = payload()
    save_feedback(data, subject="owner", issuer="issuer")
    assert rows() == []
    other = payload()
    link(hosted, other, subject="different-owner")
    save_feedback(other, subject="owner", issuer="issuer")
    assert rows() == []


def test_submission_retries_do_not_duplicate_outbox_or_mutate_local_report(hosted):
    data = payload()
    link(hosted, data)
    first = save_feedback(data, subject="owner", issuer="issuer")
    assert save_feedback(data, subject="owner", issuer="issuer") == first
    with pytest.raises(FeedbackConflict):
        save_feedback({**data, "kind": "flag"}, subject="owner", issuer="issuer")
    assert len(rows()) == 1 and len(rows("chatbot_feedback")) == 1


def test_disabled_feedback_export_retains_local_storage(hosted, monkeypatch):
    data = payload()
    link(hosted, data)
    monkeypatch.setenv("CHATBOT_FEEDBACK_EXPORT_ENABLED", "false")
    save_feedback(data, subject="owner", issuer="issuer")
    assert rows() == []
    assert len(rows("chatbot_feedback")) == 1


def test_target_change_pauses_old_queue_but_key_rotation_does_not(hosted, monkeypatch):
    data = payload()
    link(hosted, data)
    save_feedback(data, subject="owner", issuer="issuer")
    sender = Mock()
    monkeypatch.setenv("ARIZE_PROJECT_NAME", "another-project")
    assert delivery.deliver_due(config.configured(), sender=sender) == 0
    sender.assert_not_called()
    monkeypatch.setenv("ARIZE_PROJECT_NAME", "silverfund-synthetic")
    monkeypatch.setenv("ARIZE_API_KEY", "rotated-key")
    assert delivery.deliver_due(hosted, sender=sender) == 1
    assert sender.call_args.args[0].key == "rotated-key"


def test_lease_blocks_duplicate_worker_then_recovers_after_crash(hosted):
    data = payload()
    link(hosted, data)
    save_feedback(data, subject="owner", issuer="issuer")
    with closing(sqlite3.connect(delivery.storage_path())) as db, db:
        db.execute("UPDATE chatbot_feedback_outbox SET lease_until=?", (10**10,))
    sender = Mock()
    assert delivery.deliver_due(hosted, sender=sender) == 0
    assert delivery.deliver_due(hosted, sender=sender, now=10**10 + 1) == 1
    assert sender.call_count == 1


def test_fifo_prevents_old_retries_overwriting_new_ratings(hosted):
    first = payload()
    second = payload(requestId=first["requestId"], kind="thumbs_down")
    link(hosted, first)
    save_feedback(first, subject="owner", issuer="issuer")
    save_feedback(second, subject="owner", issuer="issuer")
    sender = Mock(side_effect=delivery.DeliveryError("http_503"))
    assert delivery.deliver_due(hosted, sender=sender, now=10**10) == 0
    assert sender.call_count == 1
    sender.side_effect = None
    assert delivery.deliver_due(hosted, sender=sender, now=10**10 + 10) == 2
    assert [call.args[1]["kind"] for call in sender.call_args_list] == [
        "thumbs_up",
        "thumbs_up",
        "thumbs_down",
    ]


def test_missing_ax_project_id_remains_pending(hosted, monkeypatch):
    monkeypatch.delenv("ARIZE_PROJECT_ID")
    cfg = config.configured()
    data = payload()
    link(cfg, data)
    save_feedback(data, subject="owner", issuer="issuer")
    assert delivery.deliver_due(cfg) == 0
    assert rows()[0]["last_error"] == "project_id_required"


def test_phoenix_requires_actual_insert_ack(hosted, monkeypatch, mocker):
    monkeypatch.setenv("CHATBOT_OBSERVABILITY_DESTINATION", "local_phoenix")
    monkeypatch.setenv("PHOENIX_COLLECTOR_ENDPOINT", "http://localhost:6006")
    monkeypatch.setenv("PHOENIX_API_KEY", "local-key")
    cfg = config.configured()
    data = payload()
    link(cfg, data)
    save_feedback(data, subject="owner", issuer="issuer")
    mocker.patch.object(delivery, "_post", return_value=(200, b'{"data":[]}'))
    assert delivery.deliver_due(cfg) == 0
    assert rows()[0]["state"] == "pending"


def test_http_transport_is_bounded_and_redirects_do_not_forward_keys(hosted, mocker):
    opener = mocker.patch.object(delivery, "build_opener").return_value
    opener.open.side_effect = HTTPError(
        "https://api.arize.com/v2/spans/annotate", 302, "PRIVATE", {}, None
    )
    with pytest.raises(delivery.DeliveryError, match="http_302"):
        delivery._post("https://api.arize.com/v2/spans/annotate", "secret", {})
    assert opener.open.call_args.kwargs["timeout"] == 3
    assert (
        delivery._NoRedirect().redirect_request(
            None, None, 302, None, None, "https://evil.example"
        )
        is None
    )


def test_feedback_api_correlation_uses_authenticated_identity_and_contract(
    hosted, mocker
):
    from fastapi.testclient import TestClient
    from app.auth import cognito_auth
    from app.main import create_app

    # Fresh middleware state avoids consuming another test's per-instance quota.
    test_client = TestClient(create_app())

    exporter = InMemorySpanExporter()
    provider = obs.initialize(exporter=exporter)

    @obs.traced("chatbot.request", "CHAIN")
    def stream(question, request_id, fund=None):
        obs.request_metadata(request_id)
        yield f'event: meta\ndata: {json.dumps({"requestId": request_id})}\n\n'
        yield 'event: delta\ndata: {"text":"Synthetic response"}\n\n'
        yield "event: done\ndata: {}\n\n"

    mocker.patch("app.routers.chatbot.stream_chat_events", stream)
    mocker.patch(
        "app.db.engine.connect", side_effect=AssertionError("No financial access")
    )
    post = mocker.patch.object(
        delivery, "_post", side_effect=AssertionError("No HTTP during user response")
    )
    test_client.app.dependency_overrides[cognito_auth] = lambda: {
        "sub": "owner",
        "iss": "issuer",
    }
    try:
        chat = test_client.post(
            "/chat/stream", json={"message": "Synthetic question", "fund": "quant"}
        )
        assert chat.status_code == 200
        request_id = json.loads(chat.text.split("data: ", 1)[1].split("\n", 1)[0])[
            "requestId"
        ]
        data = payload(requestId=request_id)
        response = test_client.post("/chat/feedback", json=data)
        assert response.status_code == 200
        assert response.json()["status"] == "saved"
        assert "delivered" not in response.text
        assert len(rows()) == 1
        assert provider.force_flush()
        root = exporter.get_finished_spans()[0]
        assert rows()[0]["span_id"] == f"{root.context.span_id:016x}"
        assert rows()[0]["attempts"] == 0
        post.assert_not_called()
        # Adding trace IDs to the client contract is forbidden; links are server-owned.
        assert (
            test_client.post(
                "/chat/feedback", json={**data, "traceId": "a" * 32}
            ).status_code
            == 422
        )
    finally:
        test_client.app.dependency_overrides.pop(cognito_auth, None)


def test_enqueue_failure_is_retryable_and_does_not_claim_local_save(hosted, mocker):
    from app.services.chatbot_feedback import FeedbackUnavailable

    data = payload()
    link(hosted, data)
    original = save_feedback(data, subject="owner", issuer="issuer")
    mocker.patch(
        "app.services.chatbot_feedback.enqueue",
        side_effect=sqlite3.OperationalError("PRIVATE"),
    )
    with pytest.raises(FeedbackUnavailable):
        save_feedback(payload(), subject="owner", issuer="issuer")
    assert len(rows("chatbot_feedback")) == 1
    assert rows("chatbot_feedback")[0]["feedback_id"] == original["feedbackId"]


def test_long_unicode_flag_comment_fits_ax_native_limit(hosted, monkeypatch, mocker):
    monkeypatch.setenv("CHATBOT_FEEDBACK_EXPORT_COMMENTS_ENABLED", "true")
    data = payload(kind="flag", comment="🔎" * 2000)
    link(hosted, data)
    save_feedback(data, subject="owner", issuer="issuer")
    post = mocker.patch.object(delivery, "_post", return_value=(202, b""))
    assert delivery.deliver_due(hosted) == 1
    text = post.call_args.args[2]["annotations"][0]["values"][1]["text"]
    assert len(text) <= 1500
    assert json.loads(text)["feedback_id"]


def test_outbox_delivery_respects_revoked_hosted_opt_in(hosted, monkeypatch):
    data = payload()
    link(hosted, data)
    save_feedback(data, subject="owner", issuer="issuer")
    monkeypatch.setenv("CHATBOT_HOSTED_TELEMETRY_ENABLED", "false")
    sender = Mock()
    assert delivery.deliver_due(hosted, sender=sender) == 0
    sender.assert_not_called()
    assert rows()[0]["state"] == "pending"


def test_sqlite_link_failure_cannot_interrupt_chat(hosted, mocker, caplog):
    mocker.patch.object(
        delivery.sqlite3, "connect", side_effect=RuntimeError("PRIVATE PATH")
    )
    delivery.record_link(
        str(uuid4()), "owner", "issuer", "a" * 32, "b" * 16, "quant", hosted
    )
    assert "PRIVATE PATH" not in caplog.text


@pytest.mark.parametrize("action", ["synthetic", "retry"])
def test_operator_command_requires_explicit_send(hosted, monkeypatch, mocker, action):
    from scripts import chatbot_telemetry as script

    mocker.patch.object(script, "load_dotenv")
    initialize = mocker.patch.object(script.obs, "initialize")
    send = mocker.patch.object(script.delivery, "deliver_due")
    monkeypatch.setattr("sys.argv", ["chatbot_telemetry", action])
    with pytest.raises(SystemExit):
        script.main()
    initialize.assert_not_called()
    send.assert_not_called()


def test_operator_check_is_offline_and_does_not_reveal_credentials(
    hosted, monkeypatch, mocker, capsys
):
    from scripts import chatbot_telemetry as script

    mocker.patch.object(script, "load_dotenv")
    initialize = mocker.patch.object(script.obs, "initialize")
    monkeypatch.setattr("sys.argv", ["chatbot_telemetry", "check"])
    script.main()
    output = capsys.readouterr().out
    assert "credentials not verified" in output
    assert "synthetic-private-key" not in output
    initialize.assert_not_called()


def test_operator_synthetic_uses_only_synthetic_trace_and_local_report(
    hosted, monkeypatch, mocker, capsys
):
    from scripts import chatbot_telemetry as script

    mocker.patch.object(script, "load_dotenv")
    exporter = InMemorySpanExporter()
    provider = obs.initialize(exporter=exporter)
    mocker.patch.object(script.obs, "initialize", return_value=provider)
    post = mocker.patch.object(
        delivery, "_post", side_effect=AssertionError("No real HTTP")
    )
    monkeypatch.setattr(
        "sys.argv", ["chatbot_telemetry", "synthetic", "--send", "--kind", "flag"]
    )
    script.main()
    spans = exporter.get_finished_spans()
    assert len(spans) == 1 and spans[0].name == "observability.synthetic"
    saved = json.loads(rows("chatbot_feedback")[0]["payload_json"])
    assert saved["question"] == "Synthetic test question"
    assert saved["kind"] == "flag"
    assert len(rows()) == 1
    output = capsys.readouterr().out
    assert "does not confirm hosted delivery" in output
    assert "synthetic-private-key" not in output
    post.assert_not_called()


@pytest.mark.parametrize(
    "details,expected",
    [
        (
            {
                "detail": [
                    {
                        "loc": ["body", "annotations", 0, "values", 1, "label"],
                        "type": "string_type",
                    }
                ]
            },
            (("body.annotations[].values[].label", "string_type"),),
        ),
        (
            {"errors": [{"field": "/annotations/0/record_id", "code": "required"}]},
            (("annotations[].record_id", "required"),),
        ),
        (
            {
                "errors": [
                    {"path": "annotations[0].values[1].score", "code": "invalid_type"}
                ]
            },
            (("annotations[].values[].score", "invalid_type"),),
        ),
        ({"title": "PRIVATE", "status": 422, "detail": "PRIVATE COMMENT"}, ()),
    ],
)
def test_422_extracts_only_known_locations_and_codes(details, expected):
    assert delivery._validation_issues(json.dumps(details).encode()) == expected


@pytest.mark.parametrize(
    "raw",
    [
        b"PRIVATE non-JSON body",
        b"[1,2,3]",
        b'"PRIVATE COMMENT"',
        b'{"detail": "PRIVATE QUESTION"}',
        b"[" * 2000,
        b" " * 8193,
        json.dumps(
            {
                "errors": [
                    {"loc": ["body", "PRIVATE COMMENT"], "type": "missing"},
                    {"loc": ["body", "label"], "type": "PRIVATE KEY"},
                    {"field": "annotations[0].values[0].PRIVATE", "code": "missing"},
                    {
                        "loc": ["body", "annotations", True, "record_id"],
                        "type": "missing",
                    },
                    {
                        "loc": ["body", "annotations", -1, "record_id"],
                        "type": "missing",
                    },
                ]
            }
        ).encode(),
    ],
)
def test_422_unknown_or_malformed_diagnostics_are_suppressed(raw):
    assert delivery._validation_issues(raw) == ()


def test_422_diagnostics_are_bounded_and_deduplicated():
    issues = [
        {"loc": ["body", name], "type": "missing"}
        for name in [
            "project_id",
            "project_id",
            "granularity",
            "start_time",
            "end_time",
            "annotations",
        ]
    ]
    safe = delivery._validation_issues(json.dumps({"errors": issues * 100}).encode())
    assert safe == ()  # Oversized documents are not partially trusted.
    safe = delivery._validation_issues(json.dumps({"errors": issues}).encode())
    assert len(safe) == 4 and len(set(safe)) == 4


def test_422_transport_and_retry_preserve_feedback_and_private_content(
    hosted, mocker, caplog
):
    from io import BytesIO

    data = payload()
    link(hosted, data)
    save_feedback(data, subject="owner", issuer="issuer")
    original = rows()[0]
    stored = rows("chatbot_feedback")
    private = "PRIVATE COMMENT synthetic-private-key PRIVATE ANSWER"
    raw = json.dumps(
        {
            "detail": [
                {
                    "loc": ["body", "annotations", 0, "values", 1, "text"],
                    "type": "string_too_long",
                    "msg": private,
                    "input": private,
                    "ctx": {"private": private},
                    "url": private,
                },
                {"loc": ["body", private], "type": "missing"},
                {"loc": ["body", "project_id"], "type": private},
            ],
            "title": private,
            "instance": private,
        }
    ).encode()
    stream = BytesIO(raw)
    error = HTTPError(
        "https://api.arize.com/v2/spans/annotate", 422, private, {}, stream
    )
    opener = mocker.patch.object(delivery, "build_opener").return_value
    opener.open.side_effect = error
    assert delivery.deliver_due(hosted, now=10**10) == 0
    assert stream.closed
    failed = rows()[0]
    assert failed["state"] == "pending" and failed["last_error"] == "http_422"
    assert failed["attempts"] == 1 and failed["next_attempt_at"] == 10**10 + 5
    assert failed["lease_token"] is None and failed["lease_until"] == 0
    for key in ["feedback_id", "target", "span_id", "payload_json"]:
        assert failed[key] == original[key]
    assert rows("chatbot_feedback") == stored
    assert "validation=body.annotations[].values[].text:string_too_long" in caplog.text
    for value in ["PRIVATE", "synthetic-private-key", data["requestId"], "b" * 16]:
        assert value not in caplog.text
    # Existing automatic backoff and acknowledgment still work without requeue/reset.
    assert delivery.deliver_due(hosted, now=10**10 + 4) == 0
    post = mocker.patch.object(delivery, "_post", return_value=(202, b""))
    assert delivery.deliver_due(hosted, now=10**10 + 5) == 1
    assert rows()[0]["attempts"] == 2 and rows()[0]["state"] == "delivered"
    post.assert_called_once()


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422, 500])
def test_http_error_body_reads_are_bounded_and_only_for_422(hosted, mocker, status):
    stream = Mock()
    stream.read.return_value = b"PRIVATE" * 2000
    error = HTTPError(
        "https://api.arize.com/v2/spans/annotate", status, "PRIVATE", {}, stream
    )
    mocker.patch.object(delivery, "build_opener").return_value.open.side_effect = error
    with pytest.raises(delivery.DeliveryError) as caught:
        delivery._post("https://api.arize.com/v2/spans/annotate", "secret", {})
    assert str(caught.value) == f"http_{status}" and caught.value.validation == ()
    if status == 422:
        stream.read.assert_called_once_with(8193)
    else:
        stream.read.assert_not_called()
    stream.close.assert_called_once()


def test_422_failed_diagnostic_read_keeps_status(hosted, mocker):
    stream = Mock()
    stream.read.side_effect = OSError("PRIVATE")
    error = HTTPError(
        "https://api.arize.com/v2/spans/annotate", 422, "PRIVATE", {}, stream
    )
    mocker.patch.object(delivery, "build_opener").return_value.open.side_effect = error
    with pytest.raises(delivery.DeliveryError, match="http_422") as caught:
        delivery._post("https://api.arize.com/v2/spans/annotate", "secret", {})
    assert caught.value.validation == ()
    stream.close.assert_called_once()


def test_422_problem_details_without_safe_fields_do_not_echo_text(
    hosted, mocker, caplog
):
    data = payload()
    link(hosted, data)
    save_feedback(data, subject="owner", issuer="issuer")
    error = delivery.DeliveryError(
        "http_422",
        validation=[
            {"loc": "body.project_id", "type": "PRIVATE"},
            {"loc": "PRIVATE", "type": "missing"},
        ],
    )
    sender = Mock(side_effect=error)
    assert delivery.deliver_due(hosted, sender=sender) == 0
    assert "http_422); validation=unavailable" in caplog.text
    assert "PRIVATE" not in caplog.text


@pytest.mark.parametrize(
    "body,expected",
    [
        (
            {
                "error_code": "MISSING_REQUIRED_FIELD",
                "detail": "The 'name' field is required and must be a non-empty string.",
            },
            (("body", "MISSING_REQUIRED_FIELD"),),
        ),
        (
            {
                "error_code": "INVALID_FIELD_VALUE",
                "detail": "The 'annotations[0].values[1].text' field contains PRIVATE CONTENT",
            },
            (("body.annotations[].values[].text", "INVALID_FIELD_VALUE"),),
        ),
        (
            {
                "error_code": "INVALID_ENUM_VALUE",
                "detail": "The 'granularity' field has invalid value PRIVATE",
            },
            (("body.granularity", "INVALID_ENUM_VALUE"),),
        ),
        (
            {
                "error_code": "MISSING_REQUIRED_FIELD",
                "detail": "The 'project_id' field is required.",
            },
            (("body.project_id", "MISSING_REQUIRED_FIELD"),),
        ),
        (
            {"error_code": "INVALID_FIELD_VALUE", "detail": "PRIVATE QUESTION"},
            (("body", "INVALID_FIELD_VALUE"),),
        ),
        (
            {
                "error_code": "PRIVATE KEY",
                "type": "https://arize.com/docs/ax/rest-reference/errors#validation-error",
            },
            (("body", "unprocessable_entity"),),
        ),
        ({"error_code": ["PRIVATE"], "detail": "PRIVATE"}, ()),
        ({"type": ["PRIVATE"]}, ()),
        (
            {"type": "https://private.invalid/#validation-error", "detail": "PRIVATE"},
            (),
        ),
        (
            {
                "error_code": "INVALID_FIELD_VALUE",
                "detail": "The 'PRIVATE COMMENT' field is invalid",
            },
            (("body", "INVALID_FIELD_VALUE"),),
        ),
    ],
)
def test_ax_problem_details_allowlists_reason_and_optional_field(body, expected):
    assert delivery._validation_issues(json.dumps(body).encode()) == expected


def test_problem_details_422_keeps_retry_and_span_association(hosted, mocker, caplog):
    from io import BytesIO

    data = payload()
    link(hosted, data, span_id="c" * 16)
    save_feedback(data, subject="owner", issuer="issuer")
    before = rows()[0]
    raw = json.dumps(
        {
            "status": 422,
            "title": "PRIVATE QUESTION",
            "instance": "PRIVATE KEY",
            "type": "https://arize.com/docs/ax/rest-reference/errors#validation-error",
            "error_code": "INVALID_FIELD_VALUE",
            "detail": "The 'annotations[0].values[1].text' field contains PRIVATE COMMENT synthetic-private-key",
        }
    ).encode()
    opener = mocker.patch.object(delivery, "build_opener").return_value
    opener.open.side_effect = HTTPError(
        "https://api.arize.com/v2/spans/annotate", 422, "PRIVATE", {}, BytesIO(raw)
    )
    assert delivery.deliver_due(hosted, now=10**10) == 0
    after = rows()[0]
    assert after["state"] == "pending" and after["last_error"] == "http_422"
    assert after["next_attempt_at"] == 10**10 + 5
    for name in ["feedback_id", "payload_json", "target", "span_id"]:
        assert after[name] == before[name]
    assert (
        "validation=body.annotations[].values[].text:INVALID_FIELD_VALUE" in caplog.text
    )
    for private in ["PRIVATE", "synthetic-private-key", data["requestId"], "c" * 16]:
        assert private not in caplog.text
    post = mocker.patch.object(delivery, "_post", return_value=(202, b""))
    assert delivery.deliver_due(hosted, now=10**10 + 5) == 1
    body = post.call_args.args[2]
    assert body["project_id"] == hosted.project_id
    assert body["granularity"] == "SPAN"
    record = body["annotations"][0]
    assert record["record_id"] == "c" * 16
    assert json.loads(record["values"][1]["text"])["trace_id"] == "a" * 32
    assert rows()[0]["state"] == "delivered"


@pytest.mark.parametrize(
    "detail,expected",
    [
        (
            "included_columns and excluded_columns are mutually exclusive",
            (("body", "unprocessable_entity"), ("body", "hint_conflicting_fields")),
        ),
        (
            "The 'granularity' field is required and must be a non-empty string.",
            (("body.granularity", "unprocessable_entity"),),
        ),
        (
            "score is not supported for this annotation config",
            (
                ("body", "unprocessable_entity"),
                ("body", "hint_type"),
                ("body.annotations[].values[].score", "field_mentioned"),
            ),
        ),
        ("PRIVATE COMMENT synthetic-private-key", (("body", "unprocessable_entity"),)),
        (None, (("body", "unprocessable_entity"),)),
    ],
)
def test_minimal_live_ax_problem_does_not_require_optional_machine_fields(
    detail, expected
):
    # Arize's read-only list-spans endpoint returned this minimal envelope on
    # 2026-12-08: no type URI, error_code or structured detail list.
    raw = json.dumps(
        {"status": 422, "title": "Unprocessable Entity", "detail": detail}
    ).encode()
    assert delivery._validation_issues(raw) == expected


@pytest.mark.parametrize(
    "changes",
    [{"status": "422"}, {"status": 400}, {"title": "PRIVATE"}, {"status": True}],
)
def test_minimal_problem_requires_exact_status_and_stable_title(changes):
    body = {
        "status": 422,
        "title": "Unprocessable Entity",
        "detail": "PRIVATE",
        **changes,
    }
    assert delivery._validation_issues(json.dumps(body).encode()) == ()


def test_minimal_problem_hints_never_echo_values_and_retry_exact_existing_span(
    hosted, mocker, caplog
):
    from io import BytesIO

    data = payload()
    link(hosted, data, span_id="d" * 16)
    save_feedback(data, subject="owner", issuer="issuer")
    original = rows()[0]
    raw = json.dumps(
        {
            "status": 422,
            "title": "Unprocessable Entity",
            "detail": "Annotation score is not supported: PRIVATE COMMENT synthetic-private-key 12345",
        }
    ).encode()
    mocker.patch.object(
        delivery, "build_opener"
    ).return_value.open.side_effect = HTTPError(
        "https://api.arize.com/v2/spans/annotate", 422, "PRIVATE", {}, BytesIO(raw)
    )
    assert delivery.deliver_due(hosted, now=10**10) == 0
    failed = rows()[0]
    for name in ["payload_json", "span_id", "feedback_id", "target"]:
        assert failed[name] == original[name]
    assert failed["state"] == "pending" and failed["last_error"] == "http_422"
    assert failed["next_attempt_at"] == 10**10 + 5
    assert (
        "body:unprocessable_entity,body:hint_type,body.annotations[].values[].score:field_mentioned"
        in caplog.text
    )
    for value in [
        "PRIVATE",
        "synthetic-private-key",
        "12345",
        "d" * 16,
        data["requestId"],
    ]:
        assert value not in caplog.text
    post = mocker.patch.object(delivery, "_post", return_value=(202, b""))
    assert delivery.deliver_due(hosted, now=10**10 + 5) == 1
    assert post.call_args.args[2]["annotations"][0]["record_id"] == "d" * 16


def test_problem_hints_are_bounded_fixed_vocabulary_even_for_injected_prose():
    raw = json.dumps(
        {
            "status": 422,
            "title": "Unprocessable Entity",
            "detail": "PRIVATE required enum range score text label record_id project_id SECRET",
        }
    ).encode()
    issues = delivery._validation_issues(raw)
    assert len(issues) <= 4
    assert all(code in delivery._VALIDATION_CODES for _, code in issues)
    assert all(delivery._validation_location(loc) == loc for loc, _ in issues)
    assert "PRIVATE" not in repr(issues) and "SECRET" not in repr(issues)


@pytest.mark.parametrize(
    "kind,label",
    [("thumbs_up", "thumbs_up"), ("thumbs_down", "thumbs_down"), ("flag", "flagged")],
)
def test_preexisting_422_queue_retries_as_label_only_without_rewriting_feedback(
    hosted, mocker, kind, label
):
    data = payload(kind=kind)
    link(hosted, data, span_id="e" * 16)
    save_feedback(data, subject="owner", issuer="issuer")
    # Simulate a pre-upgrade pending record. No queue migration or reset is used.
    with closing(sqlite3.connect(delivery.storage_path())) as db, db:
        db.execute(
            "UPDATE chatbot_feedback_outbox SET attempts=7, last_error='http_422', next_attempt_at=?",
            (10**10,),
        )
    original = rows()[0]
    snapshots = rows("chatbot_feedback")
    mocker.patch.object(delivery, "_post", return_value=(202, b""))
    assert delivery.deliver_due(hosted, now=10**10 - 1) == 0
    assert delivery._post.call_count == 0
    assert delivery.deliver_due(hosted, now=10**10) == 1
    body = delivery._post.call_args.args[2]
    assert body["project_id"] == hosted.project_id and body["granularity"] == "SPAN"
    record = body["annotations"][0]
    assert record["record_id"] == "e" * 16
    assert record["values"][0] == {
        "name": "silverfund_flag" if kind == "flag" else "silverfund_rating",
        "label": label,
    }
    assert set(record["values"][1]) == {"name", "text"}
    assert json.loads(record["values"][1]["text"])["trace_id"] == "a" * 32
    after = rows()[0]
    for field in [
        "feedback_id",
        "payload_json",
        "target",
        "span_id",
        "next_attempt_at",
    ]:
        assert after[field] == original[field]
    assert after["attempts"] == 8 and after["state"] == "delivered"
    assert after["last_error"] is None and after["delivered_at"] == 10**10
    assert rows("chatbot_feedback") == snapshots
    assert "PRIVATE" not in repr(body) and "synthetic-private-key" not in repr(body)


def test_flag_comment_remains_local_after_opt_in_is_revoked(
    hosted, monkeypatch, mocker
):
    data = payload(kind="flag", comment="Synthetic café note\nSecond line 🔎")
    monkeypatch.setenv("CHATBOT_FEEDBACK_EXPORT_COMMENTS_ENABLED", "true")
    link(hosted, data)
    save_feedback(data, subject="owner", issuer="issuer")
    assert "comment" in json.loads(rows()[0]["payload_json"])
    monkeypatch.delenv("CHATBOT_FEEDBACK_EXPORT_COMMENTS_ENABLED")
    post = mocker.patch.object(delivery, "_post", return_value=(202, b""))
    assert delivery.deliver_due(hosted) == 1
    context = json.loads(post.call_args.args[2]["annotations"][0]["values"][1]["text"])
    assert "comment" not in context
    assert (
        json.loads(rows("chatbot_feedback")[0]["payload_json"])["comment"]
        == data["comment"]
    )
