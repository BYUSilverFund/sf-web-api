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
    assert "do not substitute weekday guesses" in policy.lower()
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


@pytest.mark.parametrize(
    "coverage,present,status",
    [
        (date(2026, 12, 22), False, "available"),
        (date(2026, 12, 23), True, "available"),
        (date(2026, 12, 24), False, "available"),
        (None, False, "empty"),
        (None, False, "unavailable"),
    ],
)
def test_today_answer_is_short_and_cannot_turn_missing_data_into_no(
    mocker, coverage, present, status
):
    clock = financial.server_clock(NOW)
    mocker.patch.object(financial, "server_clock", return_value=clock)
    mocker.patch.object(financial, "published_nyse_session", return_value=None)
    lookup = mocker.patch.object(
        financial,
        "calendar_context",
        return_value={
            **clock,
            "status": status,
            "coverage_end": coverage,
            "market_date_recorded": present,
        },
    )
    client = mocker.patch.object(
        chatbot, "_bedrock_client", side_effect=AssertionError("No model for today")
    )
    embed = mocker.patch.object(
        chatbot, "embed_question", side_effect=AssertionError("No embeddings")
    )
    frames = list(chatbot.stream_chat_events("is today a trading day", "today-status"))
    answer = "".join(
        json.loads(f.split("data: ", 1)[1]).get("text", "") for f in frames
    )
    assert "Wednesday, December 23, 2026" in answer
    assert "New York time" in answer
    assert "UTC" not in answer and "Key points" not in answer and "###" not in answer
    assert (
        "not a trading day" not in answer
        and "not a recorded trading session" not in answer
    )
    assert len(answer) < 450 and "###" not in answer
    assert answer.startswith("Yes") if present else not answer.startswith("Yes")
    if coverage == date(2026, 12, 22):
        assert "through **2026-12-22**" in answer and "cannot determine" in answer
    lookup.assert_called_once()
    client.assert_not_called()
    embed.assert_not_called()
    assert frames[-1].startswith("event: done")


@pytest.mark.parametrize(
    "question", ["What's today's date?", "What is todays date", "What day is it today?"]
)
def test_date_only_uses_server_clock_without_database_or_model(mocker, question):
    mocker.patch.object(
        financial, "server_clock", return_value=financial.server_clock(NOW)
    )
    lookup = mocker.patch.object(
        financial, "calendar_context", side_effect=AssertionError("No database needed")
    )
    client = mocker.patch.object(
        chatbot, "_bedrock_client", side_effect=AssertionError("No model needed")
    )
    result = "".join(chatbot.stream_chat_events(question, "server-date"))
    assert "Wednesday, December 23, 2026" in result
    lookup.assert_not_called()
    client.assert_not_called()


def test_today_route_does_not_hijack_specific_financial_claims():
    assert (
        financial.calendar_answer(
            "Is today a trading day and what is CELH's price target?"
        )
        is None
    )
    assert financial.calendar_answer("What is today's portfolio value?") is None


def test_generated_answers_also_receive_current_server_date(mocker):
    mocker.patch.object(
        financial, "server_clock", return_value=financial.server_clock(NOW)
    )
    client = mocker.patch.object(chatbot, "_bedrock_client").return_value
    client.converse_stream.return_value = text_response(
        "A market price is an observed price [K2]."
    )
    list(
        chatbot.stream_chat_events(
            "What is the difference between a price target and a market price?",
            "clock-in-prompt",
        )
    )
    system = str(client.converse_stream.call_args.kwargs["system"])
    assert "Current server clock" in system and "2026-12-23" in system
    assert "not proof of a market session" in system


@pytest.mark.parametrize("fund", [None, "grad", "undergrad", "quant"])
@pytest.mark.parametrize(
    "question",
    [
        "what is today is it a trading day",
        "What is today? Is it a trading day?",
        "What's today's date, and is it a trading day?",
        "what date is it and is today a trading day",
        "What day is it today; is it a trading session?",
        "Is today a trading day? What is today's date?",
        "Please tell me what is today and is it a trading day",
        "Could you please tell me what day is today and is it a trading day?",
        "what is today, is it a trading-day please",
        "Is it a trading day today?",
    ],
)
@pytest.mark.parametrize("present", [True, False])
def test_natural_combined_date_questions_never_ask_for_a_company(
    mocker, fund, question, present
):
    clock = financial.server_clock(NOW)
    lookup = mocker.patch.object(
        financial,
        "calendar_context",
        return_value={
            **clock,
            "status": "available",
            "market_date_recorded": present,
            "coverage_end": date(2026, 12, 23) if present else date(2026, 12, 22),
        },
    )
    client = mocker.patch.object(
        chatbot, "_bedrock_client", side_effect=AssertionError("No model")
    )
    embed = mocker.patch.object(
        chatbot, "embed_question", side_effect=AssertionError("No embedding")
    )
    retrieve = mocker.patch.object(
        chatbot, "retrieve_sources", side_effect=AssertionError("No private research")
    )
    frames = list(
        chatbot.stream_chat_events(
            question,
            "natural-calendar",
            fund,
            context=[{"fund": fund, "subjects": ["CELH"]}],
        )
    )
    answer = "".join(
        json.loads(frame.split("data: ", 1)[1]).get("text", "") for frame in frames
    )
    assert "Wednesday, December 23, 2026" in answer
    assert "company" not in answer.lower() and "ticker" not in answer.lower()
    assert "Yes" in answer
    if not present:
        assert "scheduled NYSE" in answer and "database calendar ends" in answer
    assert len(answer) < 450 and "###" not in answer
    lookup.assert_called_once_with([])
    client.assert_not_called()
    embed.assert_not_called()
    retrieve.assert_not_called()
    assert frames[-1].startswith("event: done")


@pytest.mark.parametrize(
    "question",
    [
        "what is today",
        "What's today?",
        "Please tell me today's date",
        "what day of the week is today",
        "what day is it",
    ],
)
def test_natural_date_only_phrasing(mocker, question):
    mocker.patch.object(
        financial, "server_clock", return_value=financial.server_clock(NOW)
    )
    lookup = mocker.patch.object(
        financial, "calendar_context", side_effect=AssertionError("Date needs no DB")
    )
    result = financial.calendar_answer(question)
    assert "Wednesday, December 23, 2026" in result
    lookup.assert_not_called()


@pytest.mark.parametrize(
    "question",
    [
        "What is today and what is CELH's price target?",
        "Is today a trading day and list our holdings",
        "What is today's date and what is the current Grad fund value?",
        "What day is it and should I buy CELH?",
        "Is today a trading day for CELH on its exchange?",
        "What is today's price target?",
        "What is today is it a trading day and show Quant positions",
    ],
)
def test_natural_calendar_route_does_not_swallow_actual_financial_requests(question):
    assert financial.calendar_intent(question) is None
    assert financial.calendar_answer(question) is None


@pytest.mark.parametrize(
    "day,expected,early",
    [
        (date(2026, 12, 23), True, False),
        (date(2026, 12, 24), True, True),
        (date(2026, 12, 25), False, False),
        (date(2026, 12, 26), False, False),
        (date(2026, 4, 3), False, False),
        (date(2026, 7, 3), False, False),
        (date(2027, 1, 1), False, False),
        (date(2027, 6, 18), False, False),
        (date(2027, 12, 24), False, False),
        (date(2028, 1, 3), True, False),
        (date(2028, 7, 3), True, True),
        (date(2028, 7, 4), False, False),
    ],
)
def test_reviewed_nyse_schedule_includes_holidays_observance_and_early_closes(
    day, expected, early
):
    result = financial.published_nyse_session(day)
    assert result["scheduled_trading_day"] is expected
    assert result["early_close"] is early
    assert result["source"] == "https://www.nyse.com/trade/hours-calendars"
    assert "live open/closed status" in result["limitations"]


@pytest.mark.parametrize("year", [2025, 2029, 2030])
def test_published_schedule_never_extrapolates_unreviewed_years(year):
    assert financial.published_nyse_session(date(year, 12, 23)) is None


@pytest.mark.parametrize("status", ["available", "unavailable", "empty"])
def test_december_23_schedule_answers_yes_despite_incomplete_database(mocker, status):
    clock = financial.server_clock(NOW)
    mocker.patch.object(
        financial,
        "calendar_context",
        return_value={
            **clock,
            "status": status,
            "coverage_end": date(2026, 12, 22),
            "market_date_recorded": False,
        },
    )
    client = mocker.patch.object(
        chatbot, "_bedrock_client", side_effect=AssertionError("No model")
    )
    frames = list(
        chatbot.stream_chat_events(
            "what is today is it a trading day", "published-today"
        )
    )
    answer = "".join(
        json.loads(frame.split("data: ", 1)[1]).get("text", "") for frame in frames
    )
    assert answer.startswith("Yes") and "Wednesday, December 23, 2026" in answer
    assert (
        "scheduled NYSE" in answer and "NYSE calendar](https://www.nyse.com/" in answer
    )
    if status == "available":
        assert "calendar ends on **2026-12-22**" in answer
    else:
        assert "live market status or portfolio-data freshness" in answer
    assert "cannot determine" not in answer
    assert "not a trading day" not in answer
    assert (
        "whether today's portfolio data has arrived" in answer
        if status == "available"
        else "portfolio-data freshness" in answer
    )
    client.assert_not_called()


def test_published_holiday_can_answer_no_without_misreading_missing_row(mocker):
    clock = financial.server_clock(NOW.replace(day=25))
    mocker.patch.object(
        financial,
        "calendar_context",
        return_value={
            **clock,
            "status": "available",
            "coverage_end": date(2026, 12, 22),
            "market_date_recorded": False,
        },
    )
    answer = financial.calendar_answer("is today a trading day")
    assert answer.startswith("No") and "Friday, December 25, 2026" in answer
    assert "scheduled NYSE" in answer and "NYSE calendar]" in answer


def test_conflicting_observation_and_schedule_is_not_silently_overridden(mocker):
    clock = financial.server_clock(NOW.replace(day=25))
    mocker.patch.object(
        financial,
        "calendar_context",
        return_value={
            **clock,
            "status": "available",
            "coverage_end": date(2026, 12, 25),
            "market_date_recorded": True,
        },
    )
    answer = financial.calendar_answer("is today a trading day")
    assert "sources disagree" in answer and "cannot confirm" in answer
    assert not answer.startswith(("Yes", "No"))


def test_early_close_remains_a_scheduled_trading_day(mocker):
    clock = financial.server_clock(NOW.replace(day=24))
    mocker.patch.object(
        financial,
        "calendar_context",
        return_value={
            **clock,
            "status": "available",
            "coverage_end": date(2026, 12, 22),
            "market_date_recorded": False,
        },
    )
    answer = financial.calendar_answer("is today a trading day")
    assert answer.startswith("Yes") and "with an early close" in answer
    assert "already closed" not in answer


def test_no_schedule_fallback_for_local_research(mocker):
    mocker.patch.object(
        financial, "server_clock", return_value=financial.server_clock(NOW)
    )
    lookup = mocker.patch.object(
        financial, "calendar_context", side_effect=AssertionError("No shared DB")
    )
    answer = financial.calendar_answer("is today a trading day", local=True)
    assert "cannot verify" in answer
    lookup.assert_not_called()
