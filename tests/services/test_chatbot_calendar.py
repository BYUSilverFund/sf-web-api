"""Existing session-index reads: date membership is not a close-time calendar."""

from datetime import date, datetime, timezone
import json

import pytest

from app.services import (
    chatbot,
    chatbot_financial as financial,
    chatbot_knowledge as knowledge,
)
from tests.services.test_chatbot_tool_budget import text_response

NOW = datetime(2026, 12, 23, 22, tzinfo=timezone.utc)


def mock_calendar(mocker, **overrides):
    row = {
        "recorded_dates": 1753,
        "coverage_start": date(2020, 1, 2),
        "coverage_end": date(2026, 12, 22),
        "latest_recorded_date": date(2026, 12, 22),
        "market_date_recorded": False,
        "matched_dates": [date(2026, 12, 22)],
        "recorded_dates_after_portfolio": 3,
        **overrides,
    }
    connection = mocker.patch.object(
        financial.engine, "connect"
    ).return_value.__enter__.return_value
    connection.execute.return_value.mappings.return_value.one.return_value = row
    return connection


def test_existing_calendar_read_is_scoped_parameterized_and_read_only(mocker):
    connection = mock_calendar(mocker)
    result = financial.calendar_context(
        [date(2026, 12, 22), date(2026, 12, 23)],
        portfolio_as_of=date(2026, 12, 17),
        now=NOW,
    )
    assert result["matched_dates"] == [date(2026, 12, 22)]
    assert result["requested_dates_not_recorded"] == [date(2026, 12, 23)]
    assert result["market_date"] == "2026-12-23"
    assert result["portfolio_as_of"] == "2026-12-17"
    assert result["recorded_dates_after_portfolio"] == 3
    calls = connection.execute.call_args_list
    assert str(calls[0].args[0]) == "SET TRANSACTION READ ONLY"
    sql, params = calls[1].args
    assert "FROM public.calendar" in str(
        sql
    ) and "CAST(:requested_dates AS date[])" in str(sql)
    assert params["market_today"] == date(2026, 12, 23)
    assert "2026-12" not in str(sql)
    connection.commit.assert_not_called()
    assert "not a verified holiday" in result["limitations"]
    assert "no exchange, close time" in result["limitations"]


@pytest.mark.parametrize("hour,expected", [(0, "2026-12-22"), (22, "2026-12-23")])
def test_market_date_uses_server_instant_and_new_york_timezone(mocker, hour, expected):
    mock_calendar(mocker)
    result = financial.calendar_context([], now=NOW.replace(hour=hour))
    assert result["market_date"] == expected
    assert result["server_time_utc"].startswith("2026-12-23")
    assert result["recorded_dates_after_portfolio"] is None


@pytest.mark.parametrize("hour", [14, 22])
def test_present_today_does_not_establish_open_or_closed_session(mocker, hour):
    mock_calendar(
        mocker,
        coverage_end=date(2026, 12, 23),
        latest_recorded_date=date(2026, 12, 23),
        market_date_recorded=True,
    )
    result = financial.calendar_context([], now=NOW.replace(hour=hour))
    assert result["market_date_recorded"] is True
    assert "not proof the session has closed" in result["limitations"]
    assert "market_close" not in result and "session_closed" not in result


def test_empty_calendar_cannot_establish_a_holiday(mocker):
    mock_calendar(
        mocker,
        recorded_dates=0,
        coverage_start=None,
        coverage_end=None,
        latest_recorded_date=None,
        matched_dates=[],
    )
    result = financial.calendar_context([date(2026, 12, 25)], now=NOW)
    assert result["status"] == "empty"
    assert result["requested_dates_not_recorded"] == [date(2026, 12, 25)]
    assert "not a verified holiday" in result["limitations"]


def test_outage_does_not_leak_credentials_or_manufacture_calendar_data(mocker):
    mocker.patch.object(
        financial.engine, "connect", side_effect=RuntimeError("PRIVATE CONNECTION")
    )
    result = financial.calendar_context([], now=NOW)
    assert result["status"] == "unavailable"
    assert "PRIVATE" not in json.dumps(result)
    assert "coverage_end" not in result


@pytest.mark.parametrize(
    "question",
    [
        "Is December 23, 2026 a trading day?",
        "Was December 22, 2026 a trading session?",
        "Is today a trading day?",
        "What time does the market close today?",
        "Why is that the latest date?",
    ],
)
def test_session_questions_use_calendar_without_private_retrieval_or_paid_embeddings(
    mocker, question
):
    result = {
        "status": "available",
        "coverage_end": "2026-12-22",
        "matched_dates": ["2026-12-22"],
        "requested_dates_not_recorded": ["2026-12-23"],
    }
    lookup = mocker.patch.object(financial, "calendar_context", return_value=result)
    client = mocker.patch.object(chatbot, "_bedrock_client").return_value
    client.converse_stream.return_value = text_response(
        "The calendar records December 22, but has no December 23 row; that does not prove a holiday."
    )
    embed = mocker.patch.object(
        chatbot, "embed_question", side_effect=AssertionError("No paid embedding")
    )
    retrieve = mocker.patch.object(
        chatbot, "retrieve_sources", side_effect=AssertionError("No private lookup")
    )
    frames = list(chatbot.stream_chat_events(question, "calendar-mocked", "grad"))
    assert frames[-1].startswith("event: done")
    lookup.assert_called_once()
    embed.assert_not_called()
    retrieve.assert_not_called()
    request = client.converse_stream.call_args.kwargs
    assert "toolConfig" not in request
    policy = " ".join(x["text"] for x in request["system"])
    assert "Verified trading-date lookup" in policy and "2026-12-23" in policy
    assert "do not substitute weekday guesses" in policy
    assert "1–3 sentences" in policy


def test_only_rechecked_portfolio_date_is_used_for_calendar_gap(mocker):
    mocker.patch.object(
        chatbot.chatbot_fund_value,
        "latest_fund_value",
        return_value={"status": "available", "as_of_date": date(2026, 12, 22)},
    )
    lookup = mocker.patch.object(
        financial, "calendar_context", return_value={"status": "available"}
    )
    client = mocker.patch.object(chatbot, "_bedrock_client").return_value
    client.converse_stream.return_value = text_response(
        "The rechecked date is December 22; the cause of any reporting gap is unverified."
    )
    frames = list(
        chatbot.stream_chat_events(
            "Why is that the latest date?",
            "date-gap",
            "grad",
            context=[
                {"fund": "grad", "metric": "portfolio value", "as_of": "2026-12-11"}
            ],
        )
    )
    assert frames[-1].startswith("event: done")
    assert lookup.call_args.kwargs["portfolio_as_of"] == date(2026, 12, 22)
    assert (
        date(2026, 12, 11) in lookup.call_args.args[0]
    )  # membership only, never as-of evidence


def test_local_research_never_reads_shared_calendar(mocker):
    mocker.patch.object(chatbot.local_research, "configured", return_value=True)
    mocker.patch.object(chatbot.local_research, "model_enabled", return_value=True)
    lookup = mocker.patch.object(financial, "calendar_context")
    client = mocker.patch.object(chatbot, "_bedrock_client").return_value
    client.converse_stream.return_value = text_response(
        "The session calendar is unavailable in this local research mode."
    )
    list(chatbot.stream_chat_events("Is today a trading day?", "local-calendar"))
    lookup.assert_not_called()


def test_company_claims_do_not_become_calendar_questions():
    assert not knowledge.general_question(
        "Is today a trading day and what is CELH's price target?"
    )
