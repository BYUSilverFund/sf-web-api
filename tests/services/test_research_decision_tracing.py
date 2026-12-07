"""Synthetic-only decision tracing and hosted privacy; no external export."""

from unittest.mock import MagicMock

import pytest

from app import research_diagnostics
from tests.services.test_research_accuracy import worksheet


def test_diagnostics_rejects_every_private_and_unbounded_field(monkeypatch):
    span = MagicMock()
    monkeypatch.setattr(
        research_diagnostics.observability, "current_span", lambda: span
    )
    research_diagnostics.record(
        question="PRIVATE",
        answer="PRIVATE",
        document_name="PRIVATE.xlsx",
        value=123.45,
        outcome="PRIVATE",
        reason="PRIVATE",
        candidate_count=True,
        score_min=float("nan"),
    )
    span.set_attribute.assert_not_called()
    research_diagnostics.record(
        outcome="guard_abstained",
        reason="no_literal_target",
        candidate_count=8,
        score_max=20,
    )
    assert span.set_attribute.call_count == 4
    span.set_attribute.assert_any_call("research.score_max", 1.0)


def test_hosted_decision_trace_contains_no_research_payload(monkeypatch):
    from app import observability as obs
    from app.services import chatbot
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    obs.shutdown()
    for name, value in {
        "APP_ENVIRONMENT": "development",
        "CHATBOT_OBSERVABILITY_ENABLED": "true",
        "CHATBOT_OBSERVABILITY_DESTINATION": "arize_ax",
        "CHATBOT_HOSTED_TELEMETRY_ENABLED": "true",
        "ARIZE_SPACE_ID": "synthetic",
        "CHATBOT_FEEDBACK_EXPORT_ENABLED": "false",
    }.items():
        monkeypatch.setenv(name, value)
    exporter = InMemorySpanExporter()
    provider = obs.initialize(exporter=exporter)
    assert provider is not None
    monkeypatch.setattr(chatbot, "embed_question", lambda q: [0.0])
    source = worksheet()
    source["documentKey"] = "PRIVATE.xlsx"
    monkeypatch.setattr(chatbot, "retrieve_sources", lambda *a, **kw: [source])
    monkeypatch.setattr(
        chatbot, "_bedrock_client", lambda: pytest.fail("No paid model")
    )
    try:
        events = list(
            chatbot.stream_chat_events(
                "What is our target price for ZXQ?", "synthetic", "grad"
            )
        )
        assert events[-1].startswith("event: done")
        provider.force_flush()
        attributes = [dict(s.attributes) for s in exporter.get_finished_spans()]
        assert any(a.get("research.outcome") == "guard_answered" for a in attributes)
        assert any(a.get("research.path") == "deterministic" for a in attributes)
        serialized = str(attributes)
        assert all(
            secret not in serialized
            for secret in ("PRIVATE", "ZXQ", "$81", "target price for")
        )
    finally:
        obs.shutdown()
