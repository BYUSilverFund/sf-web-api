"""Opt-in local-index audit, with model and portfolio access physically blocked."""

import json
import os
from pathlib import Path

import pytest

from app.auth import cognito_auth
from app.services import chatbot


RECORDS = os.getenv("CHATBOT_AUDIT_RECORDS")


def frames(response):
    assert response.status_code == 200
    events = {}
    for frame in response.text.strip().split("\n\n"):
        event, data = frame.split("\n", 1)
        events.setdefault(event.removeprefix("event: "), []).append(
            json.loads(data.removeprefix("data: "))
        )
    assert "error" not in events
    assert "done" in events
    return events, "".join(item["text"] for item in events.get("delta", []))


@pytest.mark.skipif(
    not RECORDS, reason="Set CHATBOT_AUDIT_RECORDS for private local index"
)
def test_actual_local_index_conversation_and_discovery(
    test_client, monkeypatch, mocker
):
    monkeypatch.setenv("APP_ENVIRONMENT", "development")
    monkeypatch.setenv("CHATBOT_LOCAL_RESEARCH_DIR", RECORDS)
    monkeypatch.setenv("CHATBOT_LOCAL_RESEARCH_ALLOW_BEDROCK", "false")
    for name in (
        "_bedrock_client",
        "embed_question",
        "retrieve_sources",
        "_execute_tool",
    ):
        mocker.patch.object(
            chatbot, name, side_effect=AssertionError(name + " forbidden")
        )
    mocker.patch.object(chatbot.engine, "connect", side_effect=AssertionError("No DB"))
    test_client.app.dependency_overrides[cognito_auth] = lambda: {"sub": "local-audit"}
    results = []

    def ask(question, fund="grad", context=None):
        payload = {"message": question, "fund": fund, "context": context or []}
        response = test_client.post(
            "/chat/stream",
            json=payload,
            headers={"X-Forwarded-For": "local-index-audit"},
        )
        events, answer = frames(response)
        results.append({"request": payload, "events": events, "answer": answer})
        return events, answer

    try:
        events, answer = ask("What is the main idea why we bought Celsius?")
        assert events["meta"][0]["subjects"] == ["CELH"]
        assert "do not establish" in answer
        events, typo_answer = ask(
            "what is the main reason why bought celsusi",
            context=[{"subjects": ["APH"], "fund": "grad"}],
        )
        assert events["meta"][0]["subjects"] == ["CELH"]
        assert "CELH" in typo_answer and "Amphenol" not in typo_answer
        assert all(
            any(e["ticker"] == "CELH" for e in s["companyEvidence"])
            for s in events["sources"][0]["sources"]
        )
        events, missing_answer = ask("what is the main reason why bought zelzuis")
        assert "Which company" in missing_answer
        assert not events["sources"][0]["sources"]
        context = [{"subjects": ["CELH"], "fund": "grad"}]
        events, answer = ask("What was our target price for that?", context=context)
        assert events["meta"][0]["resolvedQuestion"].endswith("(CELH)")
        assert "95.81" in answer and "103.18" in answer
        assert "conflicting" in answer
        assert all(s["fund"] == "grad" for s in events["sources"][0]["sources"])
        _, answer = ask("What was our target price for that?", "quant", context)
        assert "Which company" in answer
        events, answer = ask("Find the valuation model for APH", context=context)
        assert ".xlsx" in answer and "original reference:" in answer
        assert "sharepoint.com" not in answer.lower()
        assert any(
            s.get("reference", {}).get("worksheet")
            for s in events["sources"][0]["sources"]
        )
        events, answer = ask("Find the valuation model for APH", "quant")
        assert "No matching" in answer and not events["sources"][0]["sources"]
        _, answer = ask("What is our target price for ZZZUNKNOWN?")
        assert "No target price can be verified" in answer
    finally:
        test_client.app.dependency_overrides.pop(cognito_auth, None)
    output = Path(".local-chatbot/development-audit-results.json")
    output.write_text(json.dumps(results, indent=2))


CASE_PATH = os.getenv("CHATBOT_RESEARCH_CASES_PATH")
CASES = json.loads(Path(CASE_PATH).read_text()) if CASE_PATH else []


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_four_saved_questions_through_route(case, test_client, mocker):
    mocker.patch.object(chatbot, "retrieve_sources", return_value=case["sources"])
    mocker.patch.object(chatbot, "embed_question", return_value=[0.0])
    mocker.patch.object(
        chatbot, "_bedrock_client", side_effect=AssertionError("No model")
    )
    mocker.patch.object(chatbot.engine, "connect", side_effect=AssertionError("No DB"))
    test_client.app.dependency_overrides[cognito_auth] = lambda: {"sub": "local-audit"}
    try:
        _, answer = frames(
            test_client.post(
                "/chat/stream",
                json={"message": case["question"], "fund": case.get("fund", "grad")},
                headers={"X-Forwarded-For": "saved-question-audit"},
            )
        )
        for expected in case["expected_fragments"]:
            assert expected in answer
        for forbidden in case.get("forbidden_fragments", []):
            assert forbidden not in answer
    finally:
        test_client.app.dependency_overrides.pop(cognito_auth, None)
