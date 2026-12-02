"""Original failing questions, using synthetic evidence instead of private research.

Assertions cover visible runtime behavior, not just prompt text. Bedrock and
portfolio database operations must never occur on the guarded research paths.
"""

import json
from copy import deepcopy

import pytest

from app.services import chatbot
from app.services.chatbot_research import research_answer, target_claims


def source(number, text, **metadata):
    return {
        "citation": number,
        "documentKey": f"synthetic-{number}.pdf",
        "page": number,
        "excerpt": text,
        "ticker": "CELH",
        **metadata,
    }


@pytest.fixture(autouse=True)
def offline(mocker):
    mocker.patch.object(
        chatbot,
        "_bedrock_client",
        side_effect=AssertionError("No model needed for guarded research"),
    )
    mocker.patch.object(
        chatbot.engine, "connect", side_effect=AssertionError("No portfolio DB access")
    )
    mocker.patch.object(
        chatbot, "_execute_tool", side_effect=AssertionError("No portfolio tool")
    )


def answer(question, sources):
    original = deepcopy(sources)
    result = "".join(chatbot._stream_answer(question, sources, "regression", "grad"))
    assert sources == original
    return result


def test_celh_conflicting_targets_are_reported_with_dates_and_citations():
    # Synthetic values, same question and failure mode as the real local case.
    sources = [
        source(3, "Our 5-year target price: $91.25", documentDate="2024-11-01"),
        source(8, "Our 5-year target price: $104.50", documentDate="2024-12-01"),
    ]
    result = answer("What is our target price for CELH?", sources)
    for fragment in (
        "91.25",
        "104.50",
        "2024-11-01",
        "2024-12-01",
        "[3]",
        "[8]",
        "conflicting",
        "no single target",
    ):
        assert fragment in result


def test_aph_street_vs_fund_vs_market_scenario_historical():
    text = """Street
Current Price: $65.10
1 year Target Price: $80.25
Differentiated View
5Y Target Price: $110.75
Bull case
5Y Target Price: $150.00
Historical targets
Prior 1 year Target Price: $70.15
"""
    sources = [
        source(
            2,
            text,
            filename="Synthetic_APH_Report_April 14, 2025.docx",
            ticker="APH",
            reference={"block": 23},
        )
    ]
    claims = target_claims(sources)
    assert [(c.amount, c.role, c.horizon) for c in claims] == [
        ("80.25", "Street / consensus", "1-year"),
        ("110.75", "Analyst / fund view", "5-year"),
        ("150.00", "Valuation scenario", "5-year"),
        ("70.15", "Historical estimate", "1-year"),
    ]
    result = answer("What target prices appear in APH research?", sources)
    assert "65.10" not in result
    assert "2025-04-14 (filename)" in result
    assert "block 23 [2]" in result
    assert "conflicting" not in result


def test_unknown_target_cannot_claim_fund_holdings_or_tool_eligibility():
    result = answer("What is our target price for $NOTINCATALOG?", [])
    assert "No target price can be verified" in result
    for unsupported in (
        "isn't a recognized ticker",
        "fund actually holds",
        "doesn't appear",
        "portfolio data",
        "checked",
    ):
        assert unsupported not in result


@pytest.mark.parametrize(
    "question",
    [
        "What are the main thesis points for CELH?",
        "Which document contains the investment thesis for APH?",
        "Show me the research supporting CELH.",
    ],
)
def test_missing_research_is_an_explicit_abstention(question):
    result = answer(question, [])
    assert "does not provide enough evidence" in result
    assert "cannot infer" in result


@pytest.mark.parametrize(
    "text",
    [
        "Current price $12.50",
        "Revenue grew 15%",
        "No target price specified",
        "Target price $broken",
        "Target price =A1*2",
    ],
)
def test_nonempty_but_insufficient_sources_do_not_create_target(text):
    result = answer("What is our target price for CELH?", [source(1, text)])
    assert "No target price can be verified" in result


def test_formula_and_cached_spreadsheet_result_not_a_verified_target():
    sources = [
        source(
            1,
            "Target price: $999.99",
            file_type="xlsm",
            reference={"worksheet": "Target Price", "row": 12},
        )
    ]
    assert target_claims(sources) == []
    assert "Spreadsheet formulas are not verified financial results" in answer(
        "CELH target price?", sources
    )


def test_sentence_punctuation_and_office_json_keep_literal_targets():
    sources = [
        source(
            1,
            json.dumps(
                {
                    "block_number": 12,
                    "text": "We derive a five-year target price of $98.12.",
                }
            ),
            reference={"block": 12},
        )
    ]
    claims = target_claims(sources)
    assert len(claims) == 1 and claims[0].amount == "98.12"
    assert claims[0].horizon == "5-year"
    assert claims[0].supporting_text == "We derive a five-year target price of $98.12."


def test_missing_attribution_and_date_are_not_guessed():
    result = answer(
        "What is our target price for CELH?", [source(1, "Target price: $88")]
    )
    assert "author not established" in result
    assert "Not supplied" in result
    assert "Analyst / fund view" not in result


def test_existing_portfolio_questions_keep_database_tool_runtime():
    assert research_answer("What is the fund's cost basis in CELH?", []) is None
    assert research_answer("What are the top holdings?", []) is None


def test_typed_citations_do_not_call_word_blocks_or_worksheets_pages():
    result = chatbot.source_contexts(
        [
            source(1, "Research", reference={"block": 12}),
            source(2, "Model", reference={"worksheet": "DCF", "row": 8}),
        ]
    )
    assert "(block 12)" in result[0]
    assert "(worksheet DCF, row 8)" in result[1]
    assert "(page" not in "".join(result)


def test_sse_regression_cannot_leak_hallucinated_partial_answer(mocker):
    sources = [
        source(2, "5-year target price $90"),
        source(7, "5-year target price $110"),
    ]
    mocker.patch.object(chatbot, "embed_question", return_value=[0.0])
    mocker.patch.object(chatbot, "retrieve_sources", return_value=sources)
    events = list(
        chatbot.stream_chat_events("What is our target price for CELH?", "req", "grad")
    )
    assert not any(e.startswith("event: error") for e in events)
    deltas = [
        json.loads(e.split("data: ", 1)[1])["text"]
        for e in events
        if e.startswith("event: delta")
    ]
    assert len(deltas) == 1 and "90" in deltas[0] and "110" in deltas[0]
    assert "event: done" in events[-1]


def test_other_company_target_cannot_answer_requested_company():
    result = answer(
        "What is our target price for CELH?",
        [source(1, "Our 5-year target price: $999", ticker="APH")],
    )
    assert "999" not in result
    assert "No target price can be verified" in result


def test_incidental_peer_mention_does_not_override_primary_ticker():
    result = answer(
        "What is our target price for CELH?",
        [source(1, "Peer CELH. Our target price: $999", ticker="APH")],
    )
    assert "999" not in result


def test_no_company_attribution_is_an_abstention():
    result = answer(
        "What is our target price for CELH?",
        [source(1, "Our target price: $999", ticker="")],
    )
    assert "No target price can be verified" in result
    assert "999" not in result


def test_unrelated_thesis_or_bare_heading_is_insufficient():
    assert "does not provide enough evidence" in answer(
        "What are the thesis points for CELH?",
        [source(1, "APH Investment Thesis " + "Diversification " * 20, ticker="APH")],
    )
    assert "not contain enough explicit investment-thesis evidence" in answer(
        "What are the thesis points for CELH?", [source(1, "Investment Thesis")]
    )


def test_sse_returns_same_filtered_sources_used_by_answer(mocker):
    sources = [
        source(1, "Our target price $90", ticker="CELH"),
        source(2, "Our target price $999", ticker="APH"),
    ]
    mocker.patch.object(chatbot, "embed_question", return_value=[0.0])
    mocker.patch.object(chatbot, "retrieve_sources", return_value=sources)
    frames = list(
        chatbot.stream_chat_events("What is our target price for CELH?", "test", "grad")
    )
    payload = json.loads(
        next(f.split("data: ", 1)[1] for f in frames if f.startswith("event: sources"))
    )
    assert payload["sources"] == sources[:1]
    assert "999" not in "".join(frames)


def test_parenthesized_horizon_is_preserved():
    claims = target_claims([source(1, "Target Price (5Y): $80.10.")])
    assert claims[0].horizon == "5-year"


def test_lowercase_ticker_does_not_bypass_company_filter():
    result = answer(
        "What is our target price for celh?",
        [
            source(1, "Our target price $90", ticker="CELH"),
            source(2, "Our target price $999", ticker="APH"),
        ],
    )
    assert "90" in result and "999" not in result


def test_limits_are_visible_in_target_answer():
    result = answer(
        "What is our target price for CELH?",
        [source(1, "Target price $90", targetSearchLimited=True)],
    )
    assert "additional targets may exist" in result


def test_target_retrieval_searches_indexed_statements_across_documents(mocker):
    from unittest.mock import MagicMock

    connection = mocker.patch.object(
        chatbot.engine, "connect"
    ).return_value.__enter__.return_value
    rows = [
        {
            "document_key": "CELH-first.pdf",
            "page": 3,
            "excerpt": "Our 5-year target price $90",
            "source_metadata": {"ticker": "CELH", "researchDate": "2024-11-01"},
        },
        {
            "document_key": "CELH-next.pdf",
            "page": 8,
            "excerpt": "Our 5-year target price $110",
            "source_metadata": {"ticker": "CELH", "researchDate": "2024-12-01"},
        },
    ]
    connection.execute.side_effect = [
        MagicMock(
            **{
                "mappings.return_value.one.return_value": {
                    "ingestion_state_table": True,
                    "embeddings_table": True,
                }
            }
        ),
        MagicMock(**{"mappings.return_value": rows}),
    ]
    # Override the autouse no-DB boundary only with a fully mocked connection.
    chatbot.engine.connect.side_effect = None
    sources = chatbot.retrieve_sources(
        [0.0], "grad", question="What is our target price for CELH?"
    )
    query, params = connection.execute.call_args.args
    assert "row_number() OVER" in query.text
    assert "PARTITION BY chunks.document_key" in query.text
    assert "documents.processing_status = 'indexed'" in query.text
    assert chatbot.FUND_FILTER_SQL in query.text
    assert "excerpt ~* :target_pattern" in query.text
    assert "CELH" not in query.text
    assert params["fund"] == "grad" and params["limit"] == 32
    assert params["target_tickers"] == ["CELH"]
    assert len(sources) == 2
    result = answer("What is our target price for CELH?", sources)
    assert "conflicting" in result and "90" in result and "110" in result
    assert "2024-11-01" in result and "2024-12-01" in result


def test_target_retrieval_retains_complete_target_block_after_intro(mocker):
    from unittest.mock import MagicMock

    connection = mocker.patch.object(
        chatbot.engine, "connect"
    ).return_value.__enter__.return_value
    text = "Introduction " * 110 + "\n\nOur target price: $90"
    connection.execute.side_effect = [
        MagicMock(
            **{
                "mappings.return_value.one.return_value": {
                    "ingestion_state_table": True,
                    "embeddings_table": True,
                }
            }
        ),
        MagicMock(
            **{
                "mappings.return_value": [
                    {
                        "document_key": "CELH.pdf",
                        "page": 1,
                        "excerpt": text,
                        "source_metadata": {"ticker": "CELH"},
                    }
                ]
            }
        ),
    ]
    chatbot.engine.connect.side_effect = None
    sources = chatbot.retrieve_sources([0.0], "grad", question="CELH target price?")
    assert sources[0]["excerpt"] == text
    assert "90" in answer("CELH target price?", sources)


@pytest.mark.parametrize(
    "text",
    [
        "There is no target price of $90.",
        "This is not a target price: $90.",
        "We do not have a 5-year target price of $90.",
    ],
)
def test_negated_targets_are_not_claims(text):
    assert target_claims([source(1, text)]) == []
    assert "No target price can be verified" in answer(
        "What is our target price for CELH?", [source(1, text)]
    )


def test_different_companies_are_not_reported_as_a_price_conflict():
    result = answer(
        "Compare target prices for CELH and APH.",
        [
            source(1, "Our 5-year target price $90", ticker="CELH"),
            source(2, "Our 5-year target price $110", ticker="APH"),
        ],
    )
    assert "conflicting" not in result
    assert "CELH" in result and "APH" in result


def test_same_numeric_value_different_precision_is_not_a_conflict():
    result = answer(
        "What is our target price for CELH?",
        [
            source(1, "Our 5-year target price $90"),
            source(2, "Our 5-year target price $90.00"),
        ],
    )
    assert "conflicting" not in result


def test_hypothetical_target_is_not_attributed_to_analyst():
    claims = target_claims(
        [source(1, "Illustrative example: five-year target price $90")]
    )
    assert claims[0].role == "Valuation scenario"


@pytest.mark.parametrize(
    "text",
    [
        "Target price $1.5 million",
        "Target price $2.5bn",
        "Target price $90%",
        "Target price $90 or $110",
        "Target price $90–110",
        "Target price $90, revised to $110",
    ],
)
def test_scale_ranges_and_revisions_do_not_become_single_dollar_targets(text):
    assert target_claims([source(1, text)]) == []
    assert "No target price can be verified" in answer(
        "What is our target price for CELH?", [source(1, text)]
    )


@pytest.mark.parametrize(
    "text", ["Nontarget price $90", "Non-target price $90", "Target price $90 cents"]
)
def test_non_targets_and_unhandled_units_are_not_prices(text):
    assert target_claims([source(1, text)]) == []
