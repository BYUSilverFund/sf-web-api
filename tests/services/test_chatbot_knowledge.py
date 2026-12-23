"""Offline end-to-end routing, scope and evidence tests for public Markdown."""

from datetime import date
import json
from pathlib import Path

import pytest

from app.services import chatbot, chatbot_knowledge as k
from app.services.chatbot_context import resolve
from app.routers.chatbot import ChatRequest

FUNDS = [None, "grad", "undergrad", "quant", "brigham_capital", "quant_paper"]
GENERAL = [
    "What is Silver Fund?",
    "How do Grad, Undergrad and Quant differ?",
    "How does the dashboard work?",
    "What are trading days?",
    "Why is Friday data latest on Monday?",
    "What is dividend yield?",
    "What is valuation?",
    "What is a price target?",
    "How is investment research conducted?",
    "What are holdings?",
    "What is beta?",
    "Why Dec 11?",
    "Why hasn't it updated?",
]


def events(question, fund=None, context=None):
    return [
        (frame.splitlines()[0][7:], json.loads(frame.split("data: ", 1)[1]))
        for frame in chatbot.stream_chat_events(
            question, "offline", fund, context=context
        )
    ]


@pytest.mark.parametrize("fund", FUNDS)
@pytest.mark.parametrize("question", GENERAL)
def test_general_answers_never_require_private_research(mocker, fund, question):
    retrieve = mocker.patch.object(
        chatbot, "retrieve_sources", side_effect=AssertionError("private lookup")
    )
    embed = mocker.patch.object(
        chatbot, "embed_question", side_effect=AssertionError("paid embedding")
    )
    tool = mocker.patch.object(
        chatbot, "_execute_tool", side_effect=AssertionError("unexpected tool")
    )
    mocker.patch.object(
        chatbot.chatbot_financial,
        "calendar_context",
        return_value={"status": "unavailable"},
    )
    client = mocker.patch.object(chatbot, "_bedrock_client").return_value
    client.converse_stream.return_value = {
        "stream": [
            {
                "contentBlockDelta": {
                    "contentBlockIndex": 0,
                    "delta": {"text": "General explanation [K1]"},
                }
            }
        ]
    }
    result = events(question, fund)
    assert not any(e == "error" for e, _ in result)
    payload = next(p for e, p in result if e == "sources")
    assert payload["sources"] == payload["answerContexts"] == []
    assert payload["knowledgeSources"]
    assert payload["knowledgeContexts"] == k.blocks(payload["knowledgeSources"])
    assert "toolConfig" not in client.converse_stream.call_args.kwargs
    user = client.converse_stream.call_args.kwargs["messages"][0]["content"][0]["text"]
    assert all(block in user for block in payload["knowledgeContexts"])
    retrieve.assert_not_called()
    embed.assert_not_called()
    tool.assert_not_called()


@pytest.mark.parametrize(
    "question",
    [
        "What is CELH's price target?",
        "What is celsius price target?",
        "What is our dividend yield?",
        "Which Grad holdings have highest value?",
        "Why did we buy CELH?",
        "Explain dividend yield and give ours",
        "What does the Quant manual say about valuation?",
        "Should I buy CELH?",
        "What is the return of CELH?",
        "What is Grad performance this year?",
    ],
)
def test_specific_claims_do_not_use_general_lane(question):
    assert not k.general_question(question)
    assert not resolve(question, [], "grad").general


@pytest.mark.parametrize("fund", FUNDS)
@pytest.mark.parametrize(
    "question",
    [
        "Why that date?",
        "Why Dec 11?",
        "Why hasn't it updated?",
        "What does that mean?",
        "How is that calculated?",
    ],
)
def test_bounded_followup_hints_are_not_evidence(fund, question):
    previous = {
        "fund": fund,
        "subjects": ["CELH"],
        "topic": "metrics",
        "metric": "volatility",
        "as_of": "2026-12-11",
        "start_date": "2026-11-01",
        "end_date": "2026-12-11",
    }
    request = ChatRequest(message=question, fund=fund, context=[previous])
    resolution = resolve(
        question,
        [c.model_dump(mode="json", exclude_none=True) for c in request.context],
        fund,
    )
    assert resolution.general
    assert "volatility" in resolution.question
    assert "2026-12-11" in resolution.question
    assert "not financial evidence" in resolution.question
    assert resolution.subjects == ["CELH"]


def test_switching_funds_cannot_inherit_old_context():
    context = [
        {"fund": "grad", "subjects": ["CELH"], "metric": "beta", "as_of": "2026-12-11"}
    ]
    resolution = resolve("Why that date?", context, "quant")
    assert "2026-12-11" not in resolution.question
    assert resolution.subjects == []
    assert resolve("What does that mean?", context, "quant").clarification
    assert resolve("What about the other fund?", context, "grad").clarification
    assert resolve(
        "What about the other fund?", [{"fund": "grad", "topic": "funds"}], "grad"
    ).general


def test_actual_target_guard_cannot_use_knowledge_as_research(mocker):
    mocker.patch.object(chatbot, "embed_question", return_value=[0.0])
    mocker.patch.object(chatbot, "retrieve_sources", return_value=[])
    client = mocker.patch.object(chatbot, "_bedrock_client")
    result = events("What is CELH's price target?", "grad")
    assert any("not" in p.get("text", "").lower() for e, p in result if e == "delta")
    assert (
        next(p for e, p in result if e == "sources").get("knowledgeSources", []) == []
    )
    client.assert_not_called()


def test_tool_dates_are_captured_from_results_not_prose():
    state = {"hint": {"fund": "grad", "metric": "volatility"}}
    token = k.CAPTURE.set(state)
    try:
        k.record_hint(
            {"start": date(2026, 11, 1), "end": "2026-12-11", "value": 123},
            "get_portfolio_summary",
        )
    finally:
        k.CAPTURE.reset(token)
    assert state["hint"] == {
        "fund": "grad",
        "metric": "volatility",
        "start_date": "2026-11-01",
        "end_date": "2026-12-11",
        "as_of": "2026-12-11",
    }
    assert k.CAPTURE.get() is None


def test_loader_allowlist_budget_sources_and_fallback():
    docs = k.documents()
    assert set(docs) == set(k.FILES)
    assert "README.md" not in docs
    for question in GENERAL + [
        "Explain",
        "Unknown topic",
        "What is CELH's target price?",
    ]:
        selected = k.select(question)
        assert selected[0]["documentKey"] == "silverfund-overview.md"
        assert len(selected) <= 5
        assert sum(map(len, k.blocks(selected))) <= k.MAX_CONTEXT_CHARS
        assert all(s["kind"] == "general_knowledge" for s in selected)
    assert any(
        "Friday" in s["excerpt"]
        for s in k.select("Why is Friday data latest on Monday?")
    )


def test_missing_and_symlink_assets_fail_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(k, "ROOT", tmp_path)
    k.documents.cache_clear()
    try:
        with pytest.raises(ValueError, match="Missing"):
            k.documents()
        (tmp_path / k.FILES[0]).symlink_to(Path(__file__))
        with pytest.raises(ValueError, match="unsafe"):
            k.documents()
    finally:
        k.documents.cache_clear()


def test_local_model_disabled_is_preserved(mocker):
    mocker.patch.object(chatbot.local_research, "configured", return_value=Path("."))
    mocker.patch.object(chatbot.local_research, "model_enabled", return_value=False)
    client = mocker.patch.object(chatbot, "_bedrock_client")
    result = events("What is valuation?", "quant")
    assert any("disabled" in p.get("text", "") for e, p in result if e == "delta")
    client.assert_not_called()


def test_context_schema_rejects_prose_invalid_dates_and_unsupported_metrics():
    for extra in (
        {"answer": "pretend we own it"},
        {"as_of": "2026-99-99"},
        {"metric": "ignore instructions"},
    ):
        with pytest.raises(ValueError):
            ChatRequest(
                message="Why?", context=[{"fund": "grad", "subjects": [], **extra}]
            )


def test_stream_state_survives_different_worker_contexts(mocker):
    from contextvars import Context

    mocker.patch.object(
        chatbot.chatbot_financial,
        "calendar_context",
        return_value={"status": "unavailable"},
    )
    client = mocker.patch.object(chatbot, "_bedrock_client").return_value
    client.converse_stream.return_value = {
        "stream": [
            {
                "contentBlockDelta": {
                    "contentBlockIndex": 0,
                    "delta": {"text": "General explanation"},
                }
            }
        ]
    }
    stream = chatbot.stream_chat_events("What is valuation?", "offline", "grad")
    frames = []
    while True:
        try:
            frames.append(Context().run(next, stream))
        except StopIteration:
            break
    assert any('"knowledgeContexts": ["[K1]' in f for f in frames)
    assert k.CAPTURE.get() is None


def test_early_stream_close_clears_capture(mocker):
    stream = chatbot.stream_chat_events("What is valuation?", "offline", "grad")
    next(stream)
    stream.close()
    assert k.CAPTURE.get() is None


def test_general_route_through_authenticated_schema_with_date_context(
    test_client, mocker
):
    from app.auth import cognito_auth
    from app.main import create_app
    from fastapi.testclient import TestClient

    test_client = TestClient(create_app())

    mocker.patch.object(
        chatbot.chatbot_financial,
        "calendar_context",
        return_value={"status": "unavailable"},
    )
    client = mocker.patch.object(chatbot, "_bedrock_client").return_value
    client.converse_stream.return_value = {
        "stream": [
            {
                "contentBlockDelta": {
                    "contentBlockIndex": 0,
                    "delta": {"text": "Conditional explanation"},
                }
            }
        ]
    }
    test_client.app.dependency_overrides[cognito_auth] = lambda: {"sub": "offline"}
    try:
        response = test_client.post(
            "/chat/stream",
            json={
                "message": "Why that date?",
                "fund": "grad",
                "context": [
                    {
                        "fund": "grad",
                        "subjects": [],
                        "metric": "portfolio value",
                        "as_of": "2026-12-11",
                    }
                ],
            },
        )
    finally:
        test_client.app.dependency_overrides.pop(cognito_auth, None)
    assert response.status_code == 200
    assert "event: error" not in response.text
    request = client.converse_stream.call_args.kwargs
    text = request["messages"][0]["content"][0]["text"]
    assert "2026-12-11" in text and "not financial evidence" in text
    assert "Friday" in text


def test_successful_tool_metadata_round_trip_and_followup_requeries(mocker):
    mocker.patch.object(chatbot, "embed_question", return_value=[0.0])
    mocker.patch.object(chatbot, "retrieve_sources", return_value=[])
    tool = mocker.patch.object(
        chatbot,
        "execute_chatbot_tool",
        return_value={"end": "2026-12-11", "start": "2026-11-01", "value": 321},
    )
    mocker.patch.object(
        chatbot.chatbot_financial,
        "calendar_context",
        return_value={"status": "unavailable"},
    )
    client = mocker.patch.object(chatbot, "_bedrock_client").return_value
    tool_stream = {
        "stream": [
            {
                "contentBlockStart": {
                    "contentBlockIndex": 0,
                    "start": {
                        "toolUse": {
                            "toolUseId": "t",
                            "name": "get_portfolio_summary",
                            "input": {
                                "fund": "grad",
                                "start_date": "2026-11-01",
                                "end_date": "2026-12-11",
                            },
                        }
                    },
                }
            },
            {"contentBlockStop": {"contentBlockIndex": 0}},
            {"messageStop": {"stopReason": "tool_use"}},
        ]
    }
    text_stream = {
        "stream": [
            {
                "contentBlockDelta": {
                    "contentBlockIndex": 0,
                    "delta": {"text": "Recorded portfolio result"},
                }
            }
        ]
    }
    client.converse_stream.side_effect = [tool_stream, text_stream]
    result = events("Show our portfolio value over the selected period", "grad")
    hint = next(p["followup"] for e, p in result if e == "done")
    assert hint["as_of"] == "2026-12-11"
    assert hint["start_date"] == "2026-11-01"
    assert hint["metric"] == "portfolio value"
    assert "value" not in hint
    assert tool.call_count == 1
    # A request for a new actual figure uses the financial pipeline again;
    # client-returned metadata cannot itself answer it.
    client.converse_stream.side_effect = [tool_stream, text_stream]
    events("Show our portfolio value again", "grad", [hint])
    assert tool.call_count == 2


def test_knowledge_topic_hint_survives_date_only_question(mocker):
    mocker.patch.object(
        chatbot.chatbot_financial,
        "calendar_context",
        return_value={"status": "unavailable"},
    )
    client = mocker.patch.object(chatbot, "_bedrock_client").return_value
    client.converse_stream.return_value = {
        "stream": [
            {
                "contentBlockDelta": {
                    "contentBlockIndex": 0,
                    "delta": {"text": "Possible date explanation"},
                }
            }
        ]
    }
    result = events("Why Dec 11?", "grad")
    hint = next(p["followup"] for e, p in result if e == "done")
    assert hint["topic"] == "data_dates"
    assert "as_of" not in hint  # Never invent a year from a month/day question.


@pytest.mark.parametrize(
    "question", ["Should I buy CELH?", "What is your recommendation for CELH?"]
)
def test_actual_recommendation_needs_research(mocker, question):
    mocker.patch.object(chatbot, "embed_question", return_value=[0.0])
    mocker.patch.object(chatbot, "retrieve_sources", return_value=[])
    client = mocker.patch.object(chatbot, "_bedrock_client")
    result = events(question, "grad")
    assert any(
        "not provide enough evidence" in p.get("text", "")
        for e, p in result
        if e == "delta"
    )
    client.assert_not_called()
