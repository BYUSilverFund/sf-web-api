import json
import os
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from app.services import chatbot, chatbot_context, chatbot_native
from app.services.chatbot_research import source_reference
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

URL = os.getenv("SF_API_NATIVE_URL")
ROOT = Path(__file__).resolve().parents[3] / "sf-chatbot"
BASELINE = ROOT / ".retrieval-runs/real-model-pilot-20261201"


@pytest.mark.parametrize(
    "file_type,kind,reference,label",
    [
        ("pdf", "pdf_page", {"page": 2}, "page 2"),
        ("pptx", "slide", {"slide": 3}, "slide 3"),
        ("docx", "block", {"block": 4}, "block 4"),
        (
            "xlsx",
            "worksheet",
            {"worksheet": "DCF", "row": 2, "cells": ["H2:L2"]},
            "worksheet DCF, cells H2:L2",
        ),
        (
            "xlsm",
            "worksheet",
            {"worksheet": "DCF", "row": 2, "cells": ["H2:L2"]},
            "worksheet DCF, cells H2:L2",
        ),
    ],
)
def test_native_format_citations_reach_exact_model_context(
    file_type, kind, reference, label
):
    source = {
        "page": 2,
        "pdfPages": [2, 4],
        "citation": 1,
        "documentKey": "originals/source." + file_type,
        "excerpt": "Literal evidence",
    }
    chatbot_native.project(
        source,
        {
            "metadata": {
                "version": 1,
                "file_type": file_type,
                "reference_kind": kind,
                "reference": reference,
                "references": [],
            }
        },
    )
    assert source_reference(source) == label
    assert label in chatbot.source_contexts([source])[0]
    if file_type == "pdf":
        assert source["pdfPages"] == [2, 4]
    else:
        assert "page" not in source and "pdfPages" not in source


@pytest.mark.parametrize("metadata_columns", [False, True])
@pytest.mark.parametrize(
    "question", ["Explain the Quant model", "What is the target price?"]
)
def test_additive_migration_preserves_legacy_retrieval(
    mocker, metadata_columns, question
):
    connection = MagicMock()
    row = {"document_key": "manual.pdf", "page": 1, "excerpt": "Legacy evidence"}
    results = [
        MagicMock(
            **{
                "mappings.return_value.one.return_value": {
                    "ingestion_state_table": True,
                    "embeddings_table": True,
                    "native_metadata": metadata_columns,
                }
            }
        )
    ]
    if metadata_columns:
        results.append(MagicMock(**{"mappings.return_value": []}))
    results.append(MagicMock(**{"mappings.return_value": [row]}))
    connection.execute.side_effect = results
    mocker.patch.object(
        chatbot.engine, "connect"
    ).return_value.__enter__.return_value = connection
    sources = chatbot.retrieve_sources([1.0], "quant", question=question)
    assert sources[0]["excerpt"] == "Legacy evidence"
    query, params = connection.execute.call_args.args
    assert params["fund"] == "quant"
    assert ("target_pattern" in params) == ("target price" in question)
    assert "chunks.metadata" not in str(query)
    if metadata_columns:
        catalog, catalog_params = connection.execute.call_args_list[1].args
        assert chatbot.FUND_FILTER_SQL in str(catalog)
        assert catalog_params["fund"] == "quant"


def test_native_no_match_does_not_fall_back_to_unrelated_legacy_sources(mocker):
    connection = MagicMock()
    connection.execute.return_value.mappings.return_value.one.return_value = {
        "ingestion_state_table": True,
        "embeddings_table": True,
        "native_metadata": True,
    }
    mocker.patch.object(
        chatbot.engine, "connect"
    ).return_value.__enter__.return_value = connection
    native = mocker.patch.object(chatbot_native, "retrieve", return_value=[])
    assert chatbot.retrieve_sources([1.0], "undergrad", question="Uber model") == []
    native.assert_called_once()
    assert connection.execute.call_count == 1


def test_native_cell_reference_is_not_a_pdf_page():
    source = {"page": 1, "citation": 1, "excerpt": "WACC 0.14"}
    chatbot_native.project(
        source,
        {
            "metadata": {
                "version": 1,
                "reference_kind": "worksheet",
                "reference": {"worksheet": "DCF & TSR", "row": 2, "cells": ["H2:L2"]},
                "references": [{"sheet": "DCF & TSR", "row": 2, "cell_range": "H2:L2"}],
            }
        },
    )
    assert "page" not in source
    assert source_reference(source) == "worksheet DCF & TSR, cells H2:L2"
    assert source["nativeReferences"][0]["cell_range"] == "H2:L2"


def test_real_database_resolves_all_twelve_download_references(
    native_connection, test_client, mocker
):
    from app.auth import cognito_auth
    from app.services import chatbot_documents

    mocker.patch.object(chatbot_documents, "engine", chatbot.engine)
    expected_sizes = {}
    s3 = mocker.patch.object(chatbot_documents, "s3_client").return_value
    s3.head_object.side_effect = lambda **params: {
        "ETag": params["IfMatch"],
        "ContentLength": expected_sizes[params["Key"]],
    }
    body = MagicMock()
    body.iter_chunks.side_effect = lambda **kwargs: iter([b"synthetic original"])
    s3.get_object.return_value = {"Body": body}
    test_client.app.dependency_overrides[cognito_auth] = lambda: {
        "sub": "existing-signed-in-user"
    }
    try:
        states = (
            native_connection.execute(
                text(
                    "SELECT metadata FROM chatbot.ingestion_state WHERE metadata ? 'source_id'"
                )
            )
            .mappings()
            .all()
        )
        assert len(states) == 12
        # Match the real stored provenance instead of inventing a source size.
        expected_sizes.update(
            (row["metadata"]["source_path"], row["metadata"].get("source_bytes", 100))
            for row in states
        )
        for row in states:
            metadata = row["metadata"]
            response = test_client.get(
                "/chat/documents/" + metadata["source_id"] + "?fund=" + metadata["fund"]
            )
            assert response.status_code == 200
            assert response.headers["x-content-sha256"] == metadata["content_hash"]
            assert response.content == b"synthetic original"
        assert s3.get_object.call_count == 12
        assert body.close.call_count >= 12
    finally:
        test_client.app.dependency_overrides.pop(cognito_auth, None)


def test_followup_retains_company_only_in_same_fund():
    assert chatbot_context.subjects("Uber revenue assumptions") == ["UBER"]
    context = [
        {
            "question": "Uber revenue assumptions",
            "subjects": ["UBER"],
            "fund": "undergrad",
        }
    ]
    same = chatbot_context.resolve(
        "What about its discount rate?", context, "undergrad"
    )
    assert same.subjects == ["UBER"] and "UBER" in same.question
    other = chatbot_context.resolve("What about its discount rate?", context, "grad")
    assert other.subjects != ["UBER"]


@pytest.fixture
def native_connection(monkeypatch):
    if not URL:
        pytest.skip("requires explicitly isolated native pilot database")
    target = make_url(URL)
    assert target.host in {
        "localhost",
        "127.0.0.1",
        "::1",
    } and target.database.startswith("sf_test_")
    engine = create_engine(
        URL, connect_args={"options": "-c default_transaction_read_only=on"}
    )
    with engine.connect() as connection:
        connection.execute(text("SET TRANSACTION READ ONLY"))
        assert (
            connection.execute(text("SHOW transaction_read_only")).scalar_one() == "on"
        )

        @contextmanager
        def bound():
            yield connection

        monkeypatch.setattr(chatbot, "engine", SimpleNamespace(connect=bound))
        yield connection
        connection.rollback()
    engine.dispose()


def cached_vector(question):
    import hashlib

    parts = [
        "bedrock-local-pilot-v1",
        "us-west-2",
        "embedding",
        "amazon.titan-embed-text-v2:0",
        question,
        0,
    ]
    key = hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()
    return json.loads((BASELINE / "model-cache" / f"{key}.json").read_text())["result"][
        "embedding"
    ]


def test_real_sql_retrieves_all_six_expected_sources_and_fund_filters(
    native_connection,
):
    cases = json.loads((BASELINE / "investment-questions.json").read_text())
    for case in cases:
        sources = chatbot.retrieve_sources(
            cached_vector(case["question"]), case["fund"], question=case["question"]
        )
        expected = set(case.get("expected_source_ids", []))
        if expected:
            assert expected.intersection(s.get("source_id") for s in sources)
            all_funds = chatbot.retrieve_sources(
                cached_vector(case["question"]), None, question=case["question"]
            )
            assert expected.intersection(s.get("source_id") for s in all_funds)
        for source in sources:
            if source.get("source_id"):
                key = source["documentKey"]
                fund = native_connection.execute(
                    text(
                        "SELECT DISTINCT fund FROM chatbot.embeddings WHERE document_key=:key"
                    ),
                    {"key": key},
                ).scalar_one()
                assert fund == case["fund"]


def test_uber_context_contains_I2_and_multiple_sections_without_FLO(native_connection):
    case = next(
        c
        for c in json.loads((BASELINE / "investment-questions.json").read_text())
        if c["id"] == "uber-formula-limits"
    )
    sources = chatbot.retrieve_sources(
        cached_vector(case["question"]), "undergrad", question=case["question"]
    )
    assert len(sources) == 5
    assert all("UBER Model" in s["documentKey"] for s in sources)
    assert any(
        s.get("reference", {}).get("worksheet") == "DCF & TSR"
        and "0.14" in s["excerpt"]
        for s in sources
    )
    sheets = {s["reference"]["worksheet"] for s in sources}
    assert {"DCF & TSR", "Forecasted Financials", "Cover"} <= sheets
    assert all("page" not in s for s in sources)
    assert any(
        "I2" in cell or cell == "B2:L2"
        for s in sources
        for cell in s["reference"].get("cells", [])
    )
    assert "not proof of absence" in "\n".join(chatbot.source_contexts(sources))


def test_all_funds_and_legacy_quant_citations_remain(native_connection):
    vector = json.loads(
        native_connection.execute(
            text(
                "SELECT embedding::text FROM chatbot.embeddings WHERE fund='quant' ORDER BY chunk_number LIMIT 1"
            )
        ).scalar_one()
    )
    quant = chatbot.retrieve_sources(
        vector, "quant", question="Quant Fund Manual policies"
    )
    assert len(quant) == 5 and all(
        s["documentKey"] == "originals/manuals/quant/Quant Fund Manual.pdf"
        for s in quant
    )
    assert quant[0]["pdfPages"] and quant[0]["page"] > 0
    # Exercise the actual strict predicate over all persisted records.
    for fund in [None, "undergrad", "grad", "quant"]:
        rows = (
            native_connection.execute(
                text(
                    "SELECT DISTINCT chunks.fund FROM chatbot.embeddings chunks WHERE TRUE "
                    + chatbot.FUND_FILTER_SQL
                ),
                {
                    "fund": fund,
                    "fund_aliases": list(chatbot.FUND_ALIASES.get(fund, ())),
                },
            )
            .scalars()
            .all()
        )
        assert set(rows) == ({"grad", "undergrad", "quant"} if fund is None else {fund})


def test_sector_entity_metadata_counts_three_companies(native_connection):
    case = next(
        c
        for c in json.loads((BASELINE / "investment-questions.json").read_text())
        if c["id"] == "it-sector"
    )
    sources = chatbot.retrieve_sources(
        cached_vector(case["question"]), "grad", question=case["question"]
    )
    assert sources[0]["entityFacts"]["distinctPrimaryCompanyCount"] == 3
    assert set(sources[0]["entityFacts"]["companies"]) == {"APH", "DELL", "KLAC"}


def test_existing_stream_runtime_uses_native_SQL_and_preserves_context(
    native_connection, monkeypatch
):
    case = next(
        c
        for c in json.loads((BASELINE / "investment-questions.json").read_text())
        if c["id"] == "uber-formula-limits"
    )
    monkeypatch.setattr(
        chatbot, "embed_question", lambda q: cached_vector(case["question"])
    )
    captured = {}

    def answer(question, sources, request_id, fund=None):
        captured.update(question=question, sources=sources, fund=fund)
        return iter(["Literal WACC is 0.14 [2]."])

    monkeypatch.setattr(chatbot, "_stream_answer", answer)
    events = list(
        chatbot.stream_chat_events(case["question"], "native-local", "undergrad")
    )
    frames = [
        json.loads(e.split("data: ", 1)[1])
        for e in events
        if e.startswith("event: sources")
    ]
    assert captured["fund"] == "undergrad"
    assert any(
        s.get("reference", {}).get("worksheet") == "DCF & TSR"
        for s in frames[0]["sources"]
    )
    assert frames[0]["answerContexts"] == chatbot.source_contexts(frames[0]["sources"])
    assert all("UBER Model" in s["documentKey"] for s in frames[0]["sources"])


def test_unknown_and_unassigned_scope_never_appear_even_in_all_funds(native_connection):
    # SELECT-only synthetic rows exercise the real predicate without changing tables.
    query = (
        """WITH chunks(fund,document_scope) AS (VALUES
       (NULL::text,'unassigned'),('bogus','fund'),('quant',NULL),('grad','fund'),(NULL,'shared'))
       SELECT count(*) FROM chunks WHERE TRUE """
        + chatbot.FUND_FILTER_SQL
    )
    assert (
        native_connection.execute(
            text(query), {"fund": None, "fund_aliases": []}
        ).scalar_one()
        == 2
    )


def test_malformed_native_reference_is_rejected():
    source = {"page": 1, "excerpt": "untrusted reference"}
    assert (
        chatbot_native.project(
            source,
            {
                "metadata": {
                    "version": 1,
                    "reference_kind": "worksheet",
                    "reference": {
                        "worksheet": "DCF",
                        "row": 2,
                        "cells": {"bad": "type"},
                    },
                }
            },
        )
        is False
    )
    assert (
        chatbot_native.project(
            source,
            {
                "metadata": {
                    "version": 1,
                    "reference_kind": "slide",
                    "reference": {"slide": True},
                }
            },
        )
        is False
    )
