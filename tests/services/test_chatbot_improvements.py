"""Conversation, evidence grouping, discovery and decision-attribution regressions."""

from app.services import chatbot
from app.services.chatbot_context import resolve
from app.services.chatbot_research import research_answer, target_answer


def source(number, text, **metadata):
    return {
        "citation": number,
        "documentKey": f"CELH-{number}.pdf",
        "page": number,
        "ticker": "CELH",
        "excerpt": text,
        **metadata,
    }


def test_followup_resolves_celsius_and_does_not_carry_financial_claims():
    first = resolve("Why did the fund buy Celsius?", [], "grad")
    assert first.subjects == ["CELH"]
    follow = resolve(
        "What was our target price for that?",
        [{"subjects": first.subjects, "fund": "grad"}],
        "grad",
    )
    assert follow.subjects == ["CELH"] and follow.question.endswith("(CELH)")


def test_context_respects_scope_switches_explicit_new_topic_and_ambiguity():
    context = [{"subjects": ["CELH"], "fund": "grad"}]
    assert resolve(
        "What was our target price for that?", context, "quant"
    ).clarification
    assert resolve("Find APH valuation model", context, "grad").subjects == ["APH"]
    assert resolve(
        "What was our target price for that?",
        [{"subjects": ["CELH", "APH"], "fund": "grad"}],
        "grad",
    ).clarification
    assert resolve(
        "What was our target price for that?",
        [*context, {"subjects": [], "fund": "grad"}],
        "grad",
    ).clarification


def test_context_never_rewrites_an_unrelated_definition():
    assert (
        resolve(
            "Define tracking error", [{"subjects": ["CELH"], "fund": "grad"}], "grad"
        ).question
        == "Define tracking error"
    )
    assert resolve("WHY DID THE FUND BUY CELSIUS?", [], "grad").subjects == ["CELH"]


def test_thesis_is_brief_and_does_not_become_a_purchase_reason():
    text = "Investment Thesis\nPoint 1: International growth\nMore distribution\nPoint 2: Improved product mix"
    answer = research_answer("Why did the fund buy CELH?", [source(1, text)])
    assert (
        "do not establish" in answer and "basis for an actual fund purchase" in answer
    )
    assert "The investment thesis for CELH was:" in answer
    assert answer.count("\n- ") == 2 and len(answer.split()) < 100
    assert "[1]" in answer


def test_explicit_fund_purchase_basis_can_be_quoted_but_recommendation_cannot():
    supported = source(
        1, "The Grad Fund purchased CELH because its distribution expanded."
    )
    answer = research_answer("Why did the fund buy CELH?", [supported])
    assert "explicitly links a purchase" in answer and "[1]" in answer
    for text in [
        "We recommend buying CELH because of growth.",
        "We purchased CELH because of growth.",
        "The Grad Fund purchased APH because CELH was expensive.",
        "It is false that the Grad Fund purchased CELH because of growth.",
    ]:
        answer = research_answer(
            "Why did the fund buy CELH?",
            [source(1, "Investment Thesis\nPoint 1: Growth\n" + text)],
        )
        assert "explicitly links a purchase" not in answer


def test_target_deduplication_retains_dates_and_all_citations():
    sources = [
        source(1, "Our 5-year target price USD 90", documentDate="2025-01-01"),
        source(2, "Our 5-year target price USD 90.00", documentDate="2025-02-01"),
        source(3, "Our 5-year target price USD 110"),
    ]
    answer = target_answer(sources)
    rows = [line for line in answer.splitlines() if line.startswith("| CELH")]
    assert len(rows) == 2
    assert "2025-01-01" in rows[0] and "2025-02-01" in rows[0]
    assert "[1]" in rows[0] and "[2]" in rows[0] and "[3]" in rows[1]
    assert "conflicting" in answer


def test_discovery_is_a_deduplicated_file_answer_not_a_generated_valuation(mocker):
    sources = [
        source(
            1,
            "Formula =A1*2",
            documentKey="APH-model.xlsx",
            filename="APH-model.xlsx",
            file_type="xlsx",
            ticker="APH",
            documentId="a" * 64,
            modelSections=["DCF", "WACC"],
        ),
        source(
            2, "Other row", documentKey="APH-model.xlsx", file_type="xlsx", ticker="APH"
        ),
    ]
    mocker.patch.object(
        chatbot,
        "_bedrock_client",
        side_effect=AssertionError("Discovery requires no model"),
    )
    answer = "".join(
        chatbot._stream_answer("Find APH valuation model", sources, "offline", "grad")
    )
    assert answer.count("**APH-model.xlsx**") == 1
    assert "DCF, WACC" in answer and "Download the original workbook" in answer
    assert "A1" not in answer


def test_api_context_request_validation_and_resolution(test_client, mocker):
    from app.auth import cognito_auth

    test_client.app.dependency_overrides[cognito_auth] = lambda: {"sub": "test"}
    retrieve = mocker.patch.object(
        chatbot, "retrieve_sources", return_value=[source(1, "Our target price USD 90")]
    )
    mocker.patch.object(chatbot, "embed_question", return_value=[0.0])
    mocker.patch.object(
        chatbot, "_bedrock_client", side_effect=AssertionError("No model")
    )
    try:
        response = test_client.post(
            "/chat/stream",
            json={
                "message": "What was our target price for that?",
                "fund": "grad",
                "context": [{"subjects": ["CELH"], "fund": "grad"}],
            },
        )
        assert response.status_code == 200 and "90" in response.text
        assert retrieve.call_args.kwargs["question"].endswith("(CELH)")
        assert "resolvedQuestion" in response.text
        assert (
            test_client.post(
                "/chat/stream",
                json={
                    "message": "that?",
                    "context": [{"subjects": ["CELH"], "fund": "grad"}] * 7,
                },
            ).status_code
            == 422
        )
        assert (
            test_client.post(
                "/chat/stream",
                json={
                    "message": "that?",
                    "context": [{"subjects": ["CELH"], "answer": "Invented price"}],
                },
            ).status_code
            == 422
        )
    finally:
        test_client.app.dependency_overrides.pop(cognito_auth, None)


def test_unsupported_purchase_claim_is_blocked_before_any_research_text_streams(mocker):
    sources = [source(1, "Investment Thesis\nPoint 1: Growth\nPoint 2: Distribution")]
    mocker.patch.object(
        chatbot,
        "_generate_answer",
        return_value=iter(
            ["The fund bought ", "CELH because the model is attractive."]
        ),
    )
    visible = list(
        chatbot._stream_answer(
            "What does the CELH research say?", sources, "test", "grad"
        )
    )
    assert len(visible) == 1
    assert "The fund bought CELH" not in visible[0]
    assert "do not establish" in visible[0]


def test_bare_why_company_and_investment_case_use_cited_thesis_not_purchase(mocker):
    sources = [source(1, "Investment Thesis\nPoint 1: Growth\nPoint 2: Distribution")]
    mocker.patch.object(
        chatbot, "_bedrock_client", side_effect=AssertionError("No model")
    )
    for question in ["Why CELH?", "What was the investment case for CELH?"]:
        answer = "".join(chatbot._stream_answer(question, sources, "test", "grad"))
        assert "The investment thesis for CELH was:" in answer
        assert "[1]" in answer


def test_grouped_targets_preserve_authorship_and_suffix_scenarios():
    answer = target_answer(
        [
            source(
                1, "Our target price USD 90", author="Alice", documentDate="2025-01-01"
            ),
            source(
                2, "Our target price USD 90.00", author="Bob", documentDate="2025-02-01"
            ),
            source(3, "Target price USD 110 (illustrative bull case)"),
        ]
    )
    assert "author: Alice" in answer and "author: Bob" in answer
    assert "Valuation scenario" in answer
    assert len([row for row in answer.splitlines() if row.startswith("| CELH")]) == 2


def test_discovery_retains_worksheets_and_original_reference_for_same_file():
    answer = research_answer(
        "Find the valuation model for APH",
        [
            source(
                1,
                "",
                ticker="APH",
                file_type="xlsx",
                documentKey="grad/APH.xlsx",
                reference={"worksheet": "DCF"},
            ),
            source(
                2,
                "",
                ticker="APH",
                file_type="xlsx",
                documentKey="grad/APH.xlsx",
                reference={"worksheet": "WACC"},
            ),
        ],
    )
    assert "DCF, WACC" in answer
    assert "grad/APH.xlsx" in answer and "[1] [2]" in answer


def test_purchase_actor_must_agree_with_source_fund():
    answer = research_answer(
        "Why did we buy CELH?",
        [
            source(
                1,
                "Investment Thesis\nPoint 1: Growth\nThe Quant Fund purchased CELH because of growth.",
                fund="grad",
            )
        ],
    )
    assert "explicitly links" not in answer


def test_literal_target_dedup_retains_unknown_and_document_author_attribution():
    answer = target_answer(
        [
            source(1, "Our 5-year target price $95.81"),
            source(2, "5-year target price $95.81"),
        ]
    )
    assert len([row for row in answer.splitlines() if row.startswith("| CELH")]) == 1
    assert "Document author’s target" in answer
    assert "author not established" in answer
    assert "[1]" in answer and "[2]" in answer


def test_method_sentence_does_not_relabel_prior_blended_target():
    from app.services.chatbot_research import target_claims

    claims = target_claims(
        [
            source(
                1,
                "We derive a 5-year target price of $95.81. Using the P/E method, we get a target price of $100.77.",
            )
        ]
    )
    assert claims[0].role == "Document author’s target"
    assert claims[1].role == "Valuation scenario"


def test_reported_celsius_typo_overrides_prior_aph_context():
    question = "what is the main reason why bought celsusi"
    result = resolve(question, [{"subjects": ["APH"], "fund": "grad"}], "grad")
    assert result.subjects == ["CELH"]
    assert result.question.endswith("(CELH)")
    assert resolve(question.upper(), [], "grad").subjects == ["CELH"]


def test_unresolved_purchase_company_clarifies_instead_of_using_unrelated_research():
    result = resolve("what is the main reason why bought zelzuis", [], "grad")
    assert result.clarification and not result.subjects
    result = resolve(
        "why did we buy it?", [{"subjects": ["APH"], "fund": "grad"}], "grad"
    )
    assert result.subjects == ["APH"]
