"""Latest fund values are verified database reads, never generated illustrations."""

from datetime import date, timedelta
from decimal import Decimal
import json

import pytest

from app.services import chatbot, chatbot_financial, chatbot_fund_value
from tests.services.test_chatbot_tool_budget import finished

pytest_plugins = ["tests.services.test_chatbot_tool_budget"]
TODAY = date(2026, 12, 14)


@pytest.mark.parametrize(
    "question",
    [
        "what is our cuurent funds vaule",
        "What is our current fund value?",
        "What is the Grad fund worth?",
        "What is our portfolio value today?",
        "Show the latest fund value",
        "What are our current fund assets?",
        "What's our fund worth?",
        "What’s our fund value?",
        "What is Grad worth?",
        "What's the Graduate fund balance?",
        "What is our current fund balance?",
    ],
)
def test_value_questions_use_database_before_research_or_model(
    pipeline, mocker, question
):
    lookup = mocker.patch.object(
        chatbot_fund_value,
        "latest_fund_value",
        return_value={
            "fund": "grad",
            "status": "available",
            "value": Decimal("123456.78"),
            "as_of_date": TODAY - timedelta(days=2),
        },
    )
    events = list(chatbot.stream_chat_events(question, "synthetic-value", "grad"))
    visible = "".join(events)
    lookup.assert_called_once_with("grad")
    assert "123,456.78" in visible and "2026-12-12" in visible
    assert "reporting units" in visible and '"intent": "fund_value"' in visible
    assert '"answerContexts": []' in visible and events[-1].startswith("event: done")
    pipeline[0].converse_stream.assert_not_called()
    chatbot.embed_question.assert_not_called()
    chatbot.retrieve_sources.assert_not_called()
    spans = finished(pipeline)
    root = next(s for s in spans if s.name == "chatbot.request")
    tool = next(s for s in spans if s.name == "chatbot.tool")
    assert tool.parent.span_id == root.context.span_id
    assert tool.attributes["tool.name"] == "get_latest_fund_value"
    assert root.attributes["research.outcome"] == "guard_answered"
    assert root.attributes["research.path"] == "deterministic"
    assert "123456" not in str([dict(s.attributes) for s in spans])


@pytest.mark.parametrize(
    "question",
    [
        "Explain fund value",
        "What does current fund value mean?",
        "What does the manual say about current fund value?",
        "What was our fund value in October 2026?",
        "Which fund has the highest value?",
        "What is our current NVIDIA holding value?",
        "What is the current fund return?",
        "What is the current Netflix valuation model?",
        "Calculate per-share NAV",
        "What's fund value mean?",
        "What is Grad worth to students?",
        "What is the value of the Grad educational track?",
        "What is Quant's balance strategy?",
        "What is portfolio value?",
        "What's portfolio value?",
        "What is a portfolio value?",
    ],
)
def test_value_route_does_not_hijack_other_intents(question):
    assert not chatbot_fund_value.is_question(question)


@pytest.mark.parametrize(
    "question",
    [
        "What is portfolio value?",
        "Explain portfolio value",
        "How do Grad, Undergrad and Quant differ?",
        "What is Grad worth to students?",
    ],
)
def test_public_tracks_and_metric_definitions_stay_general(pipeline, mocker, question):
    from tests.services.test_chatbot_tool_budget import text_response

    lookup = mocker.patch.object(chatbot_fund_value, "latest_fund_value")
    pipeline[0].converse_stream.return_value = text_response(
        "General educational explanation [K1]"
    )
    result = "".join(chatbot.stream_chat_events(question, "public-definition", "grad"))
    assert "event: done" in result and '"knowledgeSources"' in result
    lookup.assert_not_called()
    chatbot.embed_question.assert_not_called()
    chatbot.retrieve_sources.assert_not_called()
    assert "toolConfig" not in pipeline[0].converse_stream.call_args.kwargs


@pytest.mark.parametrize(
    "mode", ["missing", "exception", "local", "no_fund", "conflict"]
)
@pytest.mark.parametrize(
    "value_question", ["What is our current fund value?", "What's our fund balance?"]
)
def test_no_verified_value_never_falls_back_to_a_model(
    pipeline, mocker, mode, value_question
):
    lookup = mocker.patch.object(
        chatbot_fund_value, "latest_fund_value", return_value={"status": "unavailable"}
    )
    if mode == "exception":
        lookup.side_effect = RuntimeError("PRIVATE DB ERROR")
    if mode == "local":
        mocker.patch.object(chatbot.local_research, "configured", return_value=True)
    question = (
        value_question
        if mode != "conflict"
        else "What is Undergrad's current fund value?"
    )
    events = "".join(
        chatbot.stream_chat_events(
            question, "synthetic-unavailable", None if mode == "no_fund" else "grad"
        )
    )
    assert "event: done" in events
    assert "15,000,000" not in events and "PRIVATE" not in events
    pipeline[0].converse_stream.assert_not_called()
    chatbot.embed_question.assert_not_called()
    if mode in {"local", "no_fund", "conflict"}:
        lookup.assert_not_called()


def test_named_fund_without_selection_is_explicit(pipeline, mocker):
    lookup = mocker.patch.object(
        chatbot_fund_value, "latest_fund_value", return_value={"status": "unavailable"}
    )
    list(
        chatbot.stream_chat_events(
            "What is Grad's latest fund value?", "synthetic-named"
        )
    )
    lookup.assert_called_once_with("grad")


@pytest.mark.parametrize(
    "question",
    [
        "What is Undergrad worth?",
        "What's Undergrad's fund balance?",
        "What’s Quant worth?",
    ],
)
def test_named_value_variants_cannot_bypass_selected_fund(pipeline, mocker, question):
    lookup = mocker.patch.object(chatbot_fund_value, "latest_fund_value")
    result = "".join(
        chatbot.stream_chat_events(question, "named-variant-scope", "grad")
    )
    assert "different fund" in result and "event: done" in result
    lookup.assert_not_called()
    pipeline[0].converse_stream.assert_not_called()
    chatbot.embed_question.assert_not_called()


@pytest.mark.parametrize(
    "question,fund",
    [
        ("What is Grad worth?", "grad"),
        ("What's the Quant fund balance?", "quant"),
        ("What’s Quant Paper worth?", "quant_paper"),
    ],
)
def test_named_value_variants_without_selection_use_only_explicit_fund(
    pipeline, mocker, question, fund
):
    lookup = mocker.patch.object(
        chatbot_fund_value, "latest_fund_value", return_value={"status": "unavailable"}
    )
    result = "".join(chatbot.stream_chat_events(question, "named-variant", None))
    assert "event: done" in result
    lookup.assert_called_once_with(fund)
    pipeline[0].converse_stream.assert_not_called()
    chatbot.embed_question.assert_not_called()


@pytest.mark.parametrize("days,status", [(1, "available"), (20, "stale")])
def test_latest_value_uses_one_bounded_fund_scoped_query(mocker, days, status):
    connection = mocker.patch.object(
        chatbot_financial.engine, "connect"
    ).return_value.__enter__.return_value
    connection.execute.return_value.mappings.return_value.all.return_value = [
        {
            "date": TODAY - timedelta(days=days),
            "reference_date": TODAY,
            "value": Decimal("0.00"),
        }
    ]
    result = chatbot_financial.latest_fund_value("grad")
    assert result["value"] == 0 and result["status"] == status
    query, params = connection.execute.call_args.args
    assert "client_account_id = :account_id" in str(query)
    assert "date <= CURRENT_DATE" in str(query) and "LIMIT 2" in str(query)
    assert "NaN" in str(query) and len(params) == 1


def test_ambiguous_latest_rows_are_rejected(mocker):
    connection = mocker.patch.object(
        chatbot_financial.engine, "connect"
    ).return_value.__enter__.return_value
    row = {"date": TODAY, "reference_date": TODAY, "value": Decimal("1")}
    connection.execute.return_value.mappings.return_value.all.return_value = [row, row]
    with pytest.raises(ValueError):
        chatbot_financial.latest_fund_value("grad")


def test_stale_record_is_explicitly_not_current(mocker):
    mocker.patch.object(
        chatbot_fund_value,
        "latest_fund_value",
        return_value={
            "status": "stale",
            "value": Decimal("42"),
            "as_of_date": TODAY - timedelta(days=30),
        },
    )
    response, status = chatbot_fund_value.answer("grad")
    assert "not a current valuation" in response and status == "stale"


@pytest.mark.parametrize(
    "question",
    [
        "what is our cuurent funds vaule",
        "What is the Grad fund worth?",
        "What's our fund worth?",
        "What is Grad worth?",
    ],
)
@pytest.mark.parametrize("explanation", ["Why that date?", "What does that mean?"])
def test_direct_value_followup_preserves_date_without_financial_prose(
    pipeline, mocker, question, explanation
):
    from app.routers.chatbot import ChatRequest
    from app.services import chatbot_knowledge
    from tests.services.test_chatbot_tool_budget import text_response

    mocker.patch.object(
        chatbot_fund_value,
        "latest_fund_value",
        return_value={
            "status": "available",
            "value": Decimal("123456.78"),
            "as_of_date": date(2026, 12, 11),
        },
    )
    frames = list(chatbot.stream_chat_events(question, "combined-value", "grad"))
    followup = json.loads(frames[-1].split("data: ", 1)[1])["followup"]
    assert followup == {
        "fund": "grad",
        "subjects": [],
        "topic": "metrics",
        "metric": "portfolio value",
        "as_of": "2026-12-11",
    }
    request = ChatRequest.model_validate(
        {"message": explanation, "fund": "grad", "context": [followup]}
    )
    assert "123456" not in json.dumps(followup)
    pipeline[0].converse_stream.return_value = text_response(
        "Conditional calendar explanation [K1]"
    )
    result = list(
        chatbot.stream_chat_events(
            request.message,
            "combined-why",
            request.fund,
            context=[
                c.model_dump(mode="json", exclude_none=True) for c in request.context
            ],
        )
    )
    assert result[-1].startswith("event: done")
    prompt = pipeline[0].converse_stream.call_args.kwargs["messages"][0]["content"][0][
        "text"
    ]
    assert "2026-12-11" in prompt and "123456" not in prompt
    assert "not financial evidence" in prompt
    assert any('"knowledgeSources"' in frame for frame in result)
    chatbot.embed_question.assert_not_called()
    chatbot.retrieve_sources.assert_not_called()
    assert chatbot_knowledge.CAPTURE.get() is None
    other = "".join(
        chatbot.stream_chat_events(
            "What about the other fund?", "combined-other", "grad", context=[followup]
        )
    )
    assert "Which fund do you mean?" in other


def test_fund_worth_question_keeps_financial_scope_over_general_classification(
    pipeline, mocker
):
    lookup = mocker.patch.object(chatbot_fund_value, "latest_fund_value")
    result = "".join(
        chatbot.stream_chat_events(
            "What is the Undergrad fund worth?", "combined-scope", "grad"
        )
    )
    assert "different fund" in result and "event: done" in result
    lookup.assert_not_called()
    pipeline[0].converse_stream.assert_not_called()
    chatbot.embed_question.assert_not_called()
