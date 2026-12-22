"""Offline regressions for the deployed conversational failures."""

from datetime import date
from decimal import Decimal
import json

import pytest

from app.funds import FUND_ALIASES
from app.services import chatbot, chatbot_fund_value, chatbot_knowledge as knowledge
from app.services.chatbot_context import resolve
from app.services.chatbot_education import general_finance_answer
from tests.services.test_chatbot_tool_budget import text_response

pytest_plugins = ["tests.services.test_chatbot_tool_budget"]


def payload(question, fund=None, context=None):
    events = [
        json.loads(frame.split("data: ", 1)[1])
        for frame in chatbot.stream_chat_events(
            question, "conversation-test", fund, context=context
        )
    ]
    return "".join(event.get("text", "") for event in events)


@pytest.mark.parametrize(
    "question",
    [
        "What is the current value of each fund?",
        "Show the latest values of all available funds",
        "What is every fund worth?",
    ],
)
def test_each_fund_has_its_own_verified_date_and_coverage(pipeline, mocker, question):
    def latest(fund):
        if fund == "grad":
            return {
                "status": "available",
                "value": Decimal("100.25"),
                "as_of_date": date(2026, 12, 21),
            }
        if fund == "undergrad":
            return {
                "status": "stale",
                "value": Decimal("200.50"),
                "as_of_date": date(2026, 12, 1),
            }
        if fund == "quant":
            raise RuntimeError("PRIVATE ERROR")
        return {"status": "unavailable"}

    lookup = mocker.patch.object(
        chatbot_fund_value, "latest_fund_value", side_effect=latest
    )
    answer = payload(question)
    assert "100.25 | 2026-12-21" in answer and "200.50 | 2026-12-01" in answer
    assert "Stale" in answer and "Unavailable" in answer and "Lookup failed" in answer
    assert "PRIVATE" not in answer and "Select or name one fund" not in answer
    assert "currency unspecified" in answer and "no ranking or combined total" in answer
    assert [c.args[0] for c in lookup.call_args_list] == list(FUND_ALIASES)
    pipeline[0].converse_stream.assert_not_called()
    chatbot.embed_question.assert_not_called()


@pytest.mark.parametrize("fund,local", [("grad", False), (None, True)])
def test_each_fund_cannot_bypass_scope_or_local_database_boundary(
    pipeline, mocker, fund, local
):
    mocker.patch.object(
        chatbot.local_research, "configured", return_value=True if local else None
    )
    lookup = mocker.patch.object(chatbot_fund_value, "latest_fund_value")
    answer = payload("What is the current value of each fund?", fund)
    assert ("All Funds" if fund else "unavailable in local research mode") in answer
    lookup.assert_not_called()
    pipeline[0].converse_stream.assert_not_called()


@pytest.mark.parametrize("fund", [None, "grad", "undergrad", "quant"])
@pytest.mark.parametrize(
    "question",
    [
        "What is the difference between a price target and a market price?",
        "Compare market price and price target",
    ],
)
def test_concept_comparison_uses_markdown_not_company_research(
    pipeline, fund, question
):
    assert resolve(question, [], fund).general
    pipeline[0].converse_stream.return_value = text_response(
        "A market price is an observed trading price; a price target is a future estimate [K2]."
    )
    assert "future estimate" in payload(question, fund)
    request = pipeline[0].converse_stream.call_args.kwargs
    assert "toolConfig" not in request
    assert "price targets versus market prices" in str(request["messages"])
    chatbot.embed_question.assert_not_called()
    chatbot.retrieve_sources.assert_not_called()


@pytest.mark.parametrize(
    "question",
    [
        "What is CELH's price target?",
        "Compare CELH's market price against our price target",
        "What is the current market price of APH?",
        "What is the difference between CELH's target and market price?",
        "What is the difference between a price target and a market price and show our target?",
    ],
)
def test_actual_company_prices_and_recommendations_still_need_evidence(question):
    assert not knowledge.general_question(question)
    assert not resolve(question, [], "grad").general


@pytest.mark.parametrize(
    "question,detailed",
    [
        ("Why is that the latest date?", False),
        ("Why Dec 11?", False),
        ("Explain in detail why that is the latest date", True),
        ("Give a detailed analysis of the dates", True),
    ],
)
def test_response_budget_preserves_caveats_and_explicit_detail(question, detailed):
    policy = knowledge.response_style(question)
    assert ("necessary depth" if detailed else "1–3 sentences") in policy
    assert "Preserve essential caveats and citations" in policy
    assert "without a corresponding source check" in policy


def test_short_contextual_date_followup_uses_computed_calendar_not_guessed_weekdays(
    pipeline,
    mocker,
):
    pipeline[0].converse_stream.return_value = text_response(
        "The previously displayed date is not a live freshness check. Processing can lag completed sessions [K2]."
    )
    lookup = mocker.patch.object(
        chatbot_fund_value,
        "latest_fund_value",
        return_value={"status": "available", "as_of_date": date(2026, 12, 21)},
    )
    context = [{"fund": "grad", "metric": "portfolio value", "as_of": "2026-12-19"}]
    payload("Why is that the latest date on December 22, 2026?", "grad", context)
    request = pipeline[0].converse_stream.call_args.kwargs
    system = " ".join(x["text"] for x in request["system"])
    assert "2026-12-22 is Tuesday" in system and "2026-12-19 is Saturday" in system
    assert "Only state weekdays from these computed facts" in system
    assert "Client reference dates are unverified" in system
    assert "1–3 sentences" in system
    assert "not financial evidence" in str(request["messages"])
    assert "latest recorded value date=2026-12-21" in str(request["messages"])
    lookup.assert_called_once_with("grad")


def test_ambiguous_and_invalid_dates_never_get_a_guessed_weekday():
    for question in ["Why Dec 11?", "2026-02-30", "February 30, 2026"]:
        assert "No unambiguous complete date" in knowledge.calendar_facts(question)
    assert "2026-12-19 is Saturday" in knowledge.calendar_facts("Dec 19, 2026")


def test_deterministic_definition_is_short_but_formula_remains_available():
    short = general_finance_answer("What is tracking error?")
    assert "General finance definition" in short and "\\[" not in short
    assert len(short) < 500
    assert "\\[" in general_finance_answer("Explain tracking error")


@pytest.mark.parametrize(
    "result", [{"status": "unavailable"}, RuntimeError("PRIVATE DB ERROR")]
)
def test_date_recheck_failure_does_not_promote_client_hint(mocker, result):
    lookup = mocker.patch.object(chatbot_fund_value, "latest_fund_value")
    if isinstance(result, Exception):
        lookup.side_effect = result
    else:
        lookup.return_value = result
    response = chatbot_fund_value.date_context("grad")
    assert "Do not confirm a latest date" in response and "PRIVATE" not in response


def test_explicit_detailed_date_followup_keeps_context_and_allows_depth(pipeline):
    pipeline[0].converse_stream.return_value = text_response(
        "Detailed conditional explanation [K2]."
    )
    context = [{"fund": "grad", "metric": "volatility", "as_of": "2026-12-11"}]
    payload("Explain in detail why that is the latest date", "grad", context)
    request = pipeline[0].converse_stream.call_args.kwargs
    assert "2026-12-11" in str(request["messages"])
    assert "necessary depth" in str(request["system"])
    chatbot.embed_question.assert_not_called()
