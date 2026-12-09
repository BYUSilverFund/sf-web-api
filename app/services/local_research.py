"""Opt-in development bridge to sf-chatbot records; no database or answer runtime."""

import json
import os
from pathlib import Path
import subprocess

from app import observability as telemetry

CHATBOT_ROOT = Path(__file__).resolve().parents[3] / "sf-chatbot"


def configured():
    value = os.getenv("CHATBOT_LOCAL_RESEARCH_DIR", "").strip()
    if not value:
        return None
    if os.getenv("APP_ENVIRONMENT", "").lower() not in {"local", "dev", "development"}:
        raise RuntimeError("Local research must not be enabled outside development")
    directory = Path(value).resolve()
    if not directory.is_relative_to((CHATBOT_ROOT / ".retrieval-runs").resolve()):
        raise RuntimeError(
            "Local research records must be under sf-chatbot/.retrieval-runs"
        )
    if not (directory / "ingestion-report.json").is_file():
        raise RuntimeError("Local research ingestion report is missing")
    if not (CHATBOT_ROOT / ".venv/bin/python").is_file():
        raise RuntimeError("sf-chatbot Python environment is missing")
    return directory


def _query(request):
    directory = configured()
    if directory is None:
        raise RuntimeError("Local research is disabled")
    result = subprocess.run(
        [
            str(CHATBOT_ROOT / ".venv/bin/python"),
            "-m",
            "scripts.query_local_research",
            "--records",
            str(directory),
        ],
        input=json.dumps(request),
        capture_output=True,
        text=True,
        cwd=CHATBOT_ROOT,
        timeout=30,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(
            "Local research validation/retrieval failed; review or regenerate local records"
        )
    return json.loads(result.stdout)


def document(document_id, fund=None):
    return _query({"operation": "document", "documentId": document_id, "fund": fund})[
        "document"
    ]


@telemetry.traced("chatbot.retrieval", "RETRIEVER")
def sources(question, fund=None):
    span = telemetry.current_span()
    span.set_attribute("retrieval.data_source", "local_research")
    span.set_attribute("retrieval.source_count", 0)
    retrieved = _query({"question": question, "fund": fund})
    remaining = 24000
    selected = []
    for source in retrieved["sources"]:
        length = len(source["excerpt"])
        if length > 6000 or length > remaining:
            continue
        selected.append(source)
        remaining -= length
    if len(selected) < len(retrieved["sources"]):
        selected = [{**source, "targetSearchLimited": True} for source in selected]
    span.set_attribute("retrieval.source_count", len(selected))
    return selected


def model_enabled():
    return os.getenv("CHATBOT_LOCAL_RESEARCH_ALLOW_BEDROCK", "").lower() == "true"
