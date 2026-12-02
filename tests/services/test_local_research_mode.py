"""Local mode must never fall back to live database retrieval or portfolio tools."""

import json

import pytest

from app.services import chatbot, local_research
from app.services.chatbot_tools import InvalidToolRequest


def configure(tmp_path, monkeypatch):
    root = tmp_path / "sf-chatbot"
    directory = root / ".retrieval-runs" / "case"
    directory.mkdir(parents=True)
    (directory / "ingestion-report.json").write_text('{"processed":[]}')
    (root / ".venv/bin").mkdir(parents=True)
    (root / ".venv/bin/python").touch()
    monkeypatch.setattr(local_research, "CHATBOT_ROOT", root)
    monkeypatch.setenv("APP_ENVIRONMENT", "development")
    monkeypatch.setenv("CHATBOT_LOCAL_RESEARCH_DIR", str(directory))
    return directory


def test_mode_disabled_by_default(monkeypatch):
    monkeypatch.delenv("CHATBOT_LOCAL_RESEARCH_DIR", raising=False)
    assert local_research.configured() is None


def test_production_refuses_local_mode(tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch)
    monkeypatch.setenv("APP_ENVIRONMENT", "production")
    with pytest.raises(RuntimeError, match="outside development"):
        local_research.configured()


def test_outside_cache_directory_is_rejected(tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch)
    monkeypatch.setenv("CHATBOT_LOCAL_RESEARCH_DIR", str(tmp_path))
    with pytest.raises(RuntimeError, match=".retrieval-runs"):
        local_research.configured()


def test_bridge_uses_existing_retriever_stdin_and_preserves_references(
    tmp_path, monkeypatch, mocker
):
    directory = configure(tmp_path, monkeypatch)
    source = {
        "citation": 2,
        "documentKey": "research.pptx",
        "page": 4,
        "reference": {"slide": 4},
        "excerpt": "Evidence",
        "fund": "grad",
        "document_scope": "fund",
    }
    run = mocker.patch.object(
        local_research.subprocess,
        "run",
        return_value=mocker.Mock(
            returncode=0, stdout=json.dumps({"record_count": 16, "sources": [source]})
        ),
    )
    assert local_research.sources("Private question", "grad") == [source]
    args, kwargs = run.call_args
    assert "scripts.query_local_research" in args[0]
    assert "Private question" not in args[0]
    assert json.loads(kwargs["input"]) == {
        "question": "Private question",
        "fund": "grad",
    }
    assert kwargs["timeout"] == 30 and kwargs["cwd"] == local_research.CHATBOT_ROOT
    assert str(directory) in args[0]


def test_bridge_failure_never_falls_back_to_database(tmp_path, monkeypatch, mocker):
    configure(tmp_path, monkeypatch)
    mocker.patch.object(
        local_research.subprocess,
        "run",
        return_value=mocker.Mock(returncode=1, stderr="private details"),
    )
    mocker.patch.object(chatbot.engine, "connect", side_effect=AssertionError("No DB"))
    frames = list(chatbot.stream_chat_events("CELH target price?", "local", "grad"))
    assert any(f.startswith("event: error") for f in frames)
    assert "private details" not in "".join(frames)


def test_local_chat_skips_embedding_and_database_and_retains_mode(
    tmp_path, monkeypatch, mocker
):
    configure(tmp_path, monkeypatch)
    source = {
        "citation": 1,
        "documentKey": "CELH.pdf",
        "page": 1,
        "ticker": "CELH",
        "excerpt": "Our 5-year target price USD 90",
    }
    mocker.patch.object(local_research, "sources", return_value=[source])
    mocker.patch.object(
        chatbot, "embed_question", side_effect=AssertionError("No remote embedding")
    )
    mocker.patch.object(
        chatbot, "retrieve_sources", side_effect=AssertionError("No DB retrieval")
    )
    mocker.patch.object(
        chatbot,
        "_bedrock_client",
        side_effect=AssertionError("No model for target answers"),
    )
    frames = list(
        chatbot.stream_chat_events(
            "What is our target price for CELH?", "local", "grad"
        )
    )
    assert "local_research" in frames[0]
    assert "90" in "".join(frames)
    assert "event: done" in frames[-1]


def test_portfolio_tools_are_physically_blocked(tmp_path, monkeypatch, mocker):
    configure(tmp_path, monkeypatch)
    mocker.patch.object(chatbot.engine, "connect", side_effect=AssertionError("No DB"))
    with pytest.raises(InvalidToolRequest):
        chatbot._execute_tool("get_holding_summary", {})
    answer = "".join(
        chatbot._stream_answer("What are our holdings?", [], "local", "grad")
    )
    assert "unavailable in this test mode" in answer
