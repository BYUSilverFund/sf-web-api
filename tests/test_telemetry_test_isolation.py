"""Test the collection boundary with synthetic credentials and a forced failure."""

import os
from pathlib import Path
import subprocess
import sys


def test_failure_diagnostics_cannot_use_inherited_or_dotenv_credentials(tmp_path):
    root = Path(__file__).resolve().parents[1]
    inherited = "synthetic-inherited-arize-sentinel"
    dotenv = "synthetic-dotenv-arize-sentinel"
    probe = tmp_path / "test_failure_probe.py"
    probe.write_text(
        """from io import StringIO
import os
from unittest.mock import Mock
from dotenv import load_dotenv
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from app import observability as obs

def test_forced_failure(monkeypatch):
    assert "ARIZE_API_KEY" not in os.environ
    assert "CHATBOT_FEEDBACK_DB_PATH" not in os.environ
    assert not load_dotenv(stream=StringIO(os.environ.pop("SYNTHETIC_DOTENV")), override=True)
    assert "ARIZE_API_KEY" not in os.environ
    monkeypatch.setenv("APP_ENVIRONMENT", "development")
    monkeypatch.setenv("CHATBOT_OBSERVABILITY_ENABLED", "true")
    monkeypatch.setenv("CHATBOT_OBSERVABILITY_DESTINATION", "local_phoenix")
    monkeypatch.setenv("PHOENIX_API_KEY", "synthetic-test-key")
    factory = Mock(return_value=InMemorySpanExporter())
    monkeypatch.setattr(obs, "OTLPSpanExporter", factory)
    try:
        assert obs.initialize() is not None
        factory.assert_called_once_with(endpoint="intentionally-wrong")
    finally:
        obs.shutdown()
"""
    )
    env = {
        **os.environ,
        "ARIZE_API_KEY": inherited,
        "CHATBOT_HOSTED_TELEMETRY_ENABLED": "true",
        "CHATBOT_FEEDBACK_EXPORT_ENABLED": "true",
        "CHATBOT_FEEDBACK_DB_PATH": str(tmp_path / "must-not-create.sqlite3"),
        "SYNTHETIC_DOTENV": f"ARIZE_API_KEY={dotenv}\nCHATBOT_FEEDBACK_EXPORT_ENABLED=true\n",
        "PYTEST_ADDOPTS": "",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    # Simulate collection startup before app imports, even for a test outside
    # this repository's tests directory. No real configuration is copied.
    code = (
        "import runpy,sys,pytest; "
        "runpy.run_path('tests/conftest.py'); "
        "sys.exit(pytest.main(['-o','addopts=','-p','no:cacheprovider',"
        "'--color=no','--tb=long','-q',sys.argv[1]]))"
    )
    result = subprocess.run(
        [sys.executable, "-c", code, str(probe)],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 1
    assert "1 failed" in output and "Expected: mock" in output
    assert "synthetic-test-key" in output  # The assertion really prints its config.
    assert inherited not in output and dotenv not in output
    assert not (tmp_path / "must-not-create.sqlite3").exists()
