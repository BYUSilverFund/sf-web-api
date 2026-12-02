"""Opt-in private local regressions; private evidence never becomes a Git fixture.

CHATBOT_RESEARCH_CASES_PATH points to a reviewed JSON array with id, question,
sources, expected_fragments and forbidden_fragments. All external I/O is blocked.
"""

import json
import os
from pathlib import Path

import pytest

from app.services import chatbot


CASE_PATH = os.getenv("CHATBOT_RESEARCH_CASES_PATH")
CASES = json.loads(Path(CASE_PATH).read_text()) if CASE_PATH else []


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_reviewed_local_research_regression(case, mocker):
    mocker.patch.object(
        chatbot,
        "_bedrock_client",
        side_effect=AssertionError("Guarded cases must not call a model"),
    )
    mocker.patch.object(
        chatbot.engine,
        "connect",
        side_effect=AssertionError("No production database access"),
    )
    mocker.patch.object(
        chatbot, "_execute_tool", side_effect=AssertionError("No portfolio tools")
    )
    answer = "".join(
        chatbot._stream_answer(
            case["question"], case["sources"], case["id"], case.get("fund", "grad")
        )
    )
    for expected in case["expected_fragments"]:
        assert expected in answer
    for forbidden in case.get("forbidden_fragments", []):
        assert forbidden not in answer
