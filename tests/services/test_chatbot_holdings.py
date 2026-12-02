"""Holdings must come from a dated database snapshot, including typo regressions."""

from datetime import date
import pytest
from app.services import chatbot, chatbot_holdings
from app.services.chatbot_context import resolve


@pytest.mark.parametrize(
    "question", ["do we hold celsisu", "look at the databse do we hild celsisu"]
)
def test_exact_user_questions_route_to_database_without_research(question, mocker):
    mocker.patch.object(chatbot.local_research, "configured", return_value=True)
    lookup = mocker.patch.object(
        chatbot_holdings,
        "answer",
        return_value="Yes. Grad records CELH as of 2026-11-19.",
    )
    mocker.patch.object(
        chatbot.local_research, "sources", side_effect=AssertionError("No documents")
    )
    mocker.patch.object(
        chatbot, "_bedrock_client", side_effect=AssertionError("No model")
    )
    frames = "".join(chatbot.stream_chat_events(question, "test", "grad"))
    assert "portfolio_database" in frames and "Yes. Grad" in frames
    assert lookup.call_args.args[1:] == (["CELH"], "grad")


def test_misspelled_thesis_only_retrieves_celh():
    r = resolve("why did we buy celsisus", [], "grad")
    assert r.subjects == ["CELH"] and r.question.endswith("(CELH)")


@pytest.mark.parametrize(
    "records,shares,expected",
    [
        (1, 12, "Yes."),
        (1, -4, "short position"),
        (1, 0, "zero shares"),
        (0, None, "not listed"),
        (1, None, "quantity is missing"),
    ],
)
def test_latest_fund_snapshot_and_bound_ticker(records, shares, expected, mocker):
    connection = mocker.MagicMock()
    mocker.patch.object(
        chatbot_holdings.engine, "connect"
    ).return_value.__enter__.return_value = connection
    connection.execute.return_value.mappings.return_value.one.return_value = {
        "as_of": date(2026, 11, 19),
        "records": records,
        "shares": shares,
    }
    result = chatbot_holdings.answer("hold CELH?", ["CELH"], "grad")
    assert expected in result and "2026-11-19" in result
    sql, params = connection.execute.call_args.args
    assert "MAX(date)" in str(sql) and params == {
        "account_id": "U12702064",
        "ticker": "CELH",
    }


def test_database_failure_cannot_be_reported_as_no_position(mocker):
    mocker.patch.object(chatbot.local_research, "configured", return_value=True)
    mocker.patch.object(
        chatbot_holdings, "answer", side_effect=RuntimeError("private connection")
    )
    frames = "".join(chatbot.stream_chat_events("do we hold CELH", "test", "grad"))
    assert "cannot confirm" in frames and "private connection" not in frames


@pytest.mark.parametrize(
    "question",
    [
        "What fund holds the highest value?",
        "How are my holdings doing?",
        "What is our holding cost basis?",
    ],
)
def test_holding_checks_do_not_replace_other_portfolio_questions(question):
    assert not chatbot_holdings.holding_question(question)


@pytest.mark.parametrize(
    "holding",
    [
        "Yes. Grad records 792 shares of CELH as of 2026-11-19.",
        "CELH is not listed in the latest snapshot.",
    ],
)
def test_combined_question_answers_position_before_cited_thesis(holding, mocker):
    mocker.patch.object(chatbot.local_research, "configured", return_value=True)
    lookup = mocker.patch.object(chatbot_holdings, "answer", return_value=holding)
    retrieve = mocker.patch.object(
        chatbot.local_research,
        "sources",
        return_value=[
            {
                "citation": 1,
                "documentKey": "CELH.pdf",
                "page": 1,
                "ticker": "CELH",
                "excerpt": "Investment Thesis\nPoint 1: Celsius can capture market share",
            }
        ],
    )
    mocker.patch.object(
        chatbot, "_bedrock_client", side_effect=AssertionError("No model")
    )
    frames = "".join(
        chatbot.stream_chat_events(
            "Do we hold celsius and why did we buy it", "mixed", "grad"
        )
    )
    assert holding in frames and "investment thesis for CELH" in frames
    assert frames.index(holding) < frames.index("investment thesis")
    assert "do not establish" in frames and "[1]" in frames
    assert "portfolio_database_and_research" in frames
    lookup.assert_called_once()
    assert "CELH" in retrieve.call_args.args[0]


def test_combined_lookup_failure_still_answers_research_without_inventing_holding(
    mocker,
):
    mocker.patch.object(chatbot.local_research, "configured", return_value=True)
    mocker.patch.object(chatbot_holdings, "answer", side_effect=RuntimeError("private"))
    mocker.patch.object(chatbot.local_research, "sources", return_value=[])
    frames = "".join(
        chatbot.stream_chat_events(
            "Do we hold CELH and why did we buy it", "mixed", "grad"
        )
    )
    assert "cannot confirm" in frames and "event: done" in frames
    assert "Yes." not in frames


def test_list_all_holdings_uses_latest_selected_fund_snapshot(mocker):
    connection = mocker.MagicMock()
    mocker.patch.object(
        chatbot_holdings.engine, "connect"
    ).return_value.__enter__.return_value = connection
    connection.execute.return_value.mappings.return_value.all.return_value = [
        {"as_of": date(2026, 11, 19), "ticker": "APH", "shares": 10},
        {"as_of": date(2026, 11, 19), "ticker": "CELH", "shares": -5},
        {"as_of": date(2026, 11, 19), "ticker": "ZERO", "shares": 0},
        {"as_of": date(2026, 11, 19), "ticker": "MISSING", "shares": None},
    ]
    result = chatbot_holdings.answer("what do we hold", [], "grad")
    assert "2026-11-19" in result and "| APH | 10 | Long |" in result
    assert "| CELH | 5 | Short |" in result and "ZERO" not in result
    assert "Cannot confirm open position" in result
    sql, params = connection.execute.call_args.args
    assert params == {"account_id": "U12702064"}
    assert "MAX(date)" in str(sql)
    assert str(sql).count("client_account_id = :account_id") == 2


def test_reported_holdings_conversation_never_reaches_research_or_model(mocker):
    import json

    mocker.patch.object(chatbot.local_research, "configured", return_value=True)
    lookup = mocker.patch.object(
        chatbot_holdings, "answer", return_value="Grad recorded holdings: APH, CELH."
    )
    mocker.patch.object(
        chatbot.local_research, "sources", side_effect=AssertionError("No research")
    )
    mocker.patch.object(
        chatbot, "_bedrock_client", side_effect=AssertionError("No model")
    )
    first = list(chatbot.stream_chat_events("what do we hold", "list", "grad"))
    meta = json.loads(first[0].split("data: ", 1)[1])
    assert meta["intent"] == "holdings"
    context = [{"subjects": [], "fund": "grad", "intent": meta["intent"]}]
    result = "".join(
        chatbot.stream_chat_events("all of them", "follow", "grad", context=context)
    )
    assert "portfolio_database" in result and "Grad recorded holdings" in result
    assert lookup.call_args.args == ("List all holdings", [], "grad")
    assert resolve("all of them", context, "quant").clarification
    assert resolve("all of them", [], "grad").clarification


@pytest.mark.parametrize(
    "rows,expected",
    [
        ([], "no dated holdings"),
        ([{"as_of": None, "ticker": None, "shares": None}], "no dated holdings"),
        (
            [{"as_of": date(2026, 11, 19), "ticker": "ZERO", "shares": 0}],
            "no nonzero positions",
        ),
    ],
)
def test_empty_holdings_snapshots(rows, expected, mocker):
    connection = mocker.MagicMock()
    mocker.patch.object(
        chatbot_holdings.engine, "connect"
    ).return_value.__enter__.return_value = connection
    connection.execute.return_value.mappings.return_value.all.return_value = rows
    assert expected in chatbot_holdings.answer("list holdings", [], "grad")


@pytest.mark.parametrize(
    "question",
    [
        "Which Grad holdings have the highest value?",
        "Show the largest positions",
        "What are our top holdings?",
    ],
)
def test_highest_value_question_uses_database_in_local_mode(question, mocker):
    mocker.patch.object(chatbot.local_research, "configured", return_value=True)
    rank = mocker.patch.object(
        chatbot_holdings,
        "highest_value_holdings",
        return_value="Grad ranked holdings as of 2026-11-19.",
    )
    mocker.patch.object(
        chatbot.local_research, "sources", side_effect=AssertionError("No research")
    )
    mocker.patch.object(
        chatbot, "_bedrock_client", side_effect=AssertionError("No model")
    )
    result = "".join(chatbot.stream_chat_events(question, "rank", "grad"))
    assert "portfolio_database" in result and "Grad ranked holdings" in result
    assert "unavailable in this test mode" not in result
    rank.assert_called_once_with("grad")


def test_highest_value_snapshot_orders_signed_values_and_discloses_missing(mocker):
    connection = mocker.MagicMock()
    mocker.patch.object(
        chatbot_holdings.engine, "connect"
    ).return_value.__enter__.return_value = connection

    def row(ticker, shares, value):
        return {
            "as_of": date(2026, 11, 19),
            "ticker": ticker,
            "shares": shares,
            "value": value,
        }

    connection.execute.return_value.mappings.return_value.all.return_value = [
        row("CELH", 10, 500),
        row("APH", 10, 2000),
        row("SHORT", -10, -100),
        row("ZERO", 0, 0),
        row("MISSING", 10, None),
        row("NAN", 10, "NaN"),
    ]
    result = chatbot_holdings.answer(
        "Which Grad holdings have the highest value?", [], "grad"
    )
    assert "2026-11-19" in result and "| 1 | APH | $2,000.00 |" in result
    assert result.index("APH") < result.index("CELH") < result.index("SHORT")
    assert "$-100.00" in result and "ZERO" not in result
    assert "2 position(s)" in result and "available values only" in result
    sql, params = connection.execute.call_args.args
    assert params == {"account_id": "U12702064"}
    assert (
        "MAX(date)" in str(sql)
        and str(sql).count("client_account_id = :account_id") == 2
    )
    assert "COUNT(h.value) = COUNT(h.ticker)" in str(sql)


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [{"as_of": None, "ticker": None, "shares": None, "value": None}],
        [{"as_of": date(2026, 11, 19), "ticker": "APH", "shares": 10, "value": None}],
    ],
)
def test_ranking_without_values_never_invents_results(rows, mocker):
    connection = mocker.MagicMock()
    mocker.patch.object(
        chatbot_holdings.engine, "connect"
    ).return_value.__enter__.return_value = connection
    connection.execute.return_value.mappings.return_value.all.return_value = rows
    result = chatbot_holdings.answer("highest-value holdings", [], "grad")
    assert (
        "no dated holdings" in result or "No nonzero holdings with verifiable" in result
    )
    assert "$" not in result


def test_ranking_fund_conflict_and_database_failure_are_safe(mocker):
    rank = mocker.patch.object(
        chatbot_holdings, "highest_value_holdings", side_effect=RuntimeError("private")
    )
    conflict = "".join(
        chatbot.stream_chat_events(
            "Which Quant holdings have the highest value?", "conflict", "grad"
        )
    )
    assert "Please clarify" in conflict
    rank.assert_not_called()
    failed = "".join(
        chatbot.stream_chat_events(
            "Which Grad holdings have the highest value?", "failed", "grad"
        )
    )
    assert "cannot confirm" in failed and "private" not in failed
    assert "no dated holdings" not in failed


@pytest.mark.parametrize(
    "question",
    [
        "Which holdings have the highest return?",
        "Which holdings have the highest dividend yield?",
        "Which fund holds the highest value?",
    ],
)
def test_value_ranking_does_not_replace_other_financial_intents(question):
    assert not chatbot_holdings.ranking_question(question)
