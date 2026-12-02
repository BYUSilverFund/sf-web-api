"""Explicit, non-production telemetry destinations; no network or implicit SDK env.

AX HTTP OTLP authentication is different from Phoenix bearer authentication.
Only documented provider hosts are accepted, preventing accidental secret export.
"""

from dataclasses import dataclass, field
import json
import os
import re
from urllib.parse import urlsplit, urlunsplit


LOCAL_ENVIRONMENTS = {"local", "development", "dev"}


def enabled(name):
    return os.getenv(name, "").strip().lower() == "true"


def _required(name):
    value = os.getenv(name, "").strip()
    if not value or len(value) > 1024 or any(ord(c) < 32 for c in value):
        raise ValueError("Missing or invalid telemetry setting")
    return value


def _url(value):
    url = urlsplit(value)
    if (
        not url.hostname
        or url.username
        or url.password
        or url.query
        or url.fragment
        or any(ord(c) <= 32 for c in value)
    ):
        raise ValueError("Invalid collector URL")
    return url


def collector_endpoint(value: str) -> str:
    """Backward-compatible loopback-only Phoenix HTTP/protobuf endpoint."""
    url = _url(value)
    if (
        url.scheme not in {"http", "https"}
        or url.hostname not in {"localhost", "127.0.0.1", "::1"}
        or url.path.rstrip("/") not in {"", "/v1/traces"}
    ):
        raise ValueError("Expected a loopback Phoenix HTTP collector URL")
    return urlunsplit((url.scheme, url.netloc, "/v1/traces", "", ""))


@dataclass(frozen=True)
class Destination:
    kind: str
    endpoint: str
    project: str
    key: str = field(repr=False)
    space: str = ""
    project_id: str = ""
    api_endpoint: str = ""

    @property
    def headers(self):
        if self.kind == "arize_ax":
            return {"arize-space-id": self.space, "arize-api-key": self.key}
        return {"Authorization": f"Bearer {self.key}"}

    @property
    def target(self):
        # Stable across key rotation; never store credentials in SQLite.
        return json.dumps(
            {k: v for k, v in vars(self).items() if k != "key"}, sort_keys=True
        )


def configured(*, require_key=True):
    if not enabled("CHATBOT_OBSERVABILITY_ENABLED"):
        return None
    kind = os.getenv("CHATBOT_OBSERVABILITY_DESTINATION", "local_phoenix").strip()
    if kind == "disabled":
        return None
    if os.getenv("APP_ENVIRONMENT", "").strip().lower() not in LOCAL_ENVIRONMENTS:
        raise ValueError("Telemetry requires an explicit development environment")
    if kind not in {"local_phoenix", "phoenix_cloud", "arize_ax"}:
        raise ValueError("Unknown telemetry destination")
    hosted = kind != "local_phoenix"
    if hosted and not enabled("CHATBOT_HOSTED_TELEMETRY_ENABLED"):
        raise ValueError("Hosted telemetry requires explicit opt-in")
    prefix = "ARIZE" if kind == "arize_ax" else "PHOENIX"
    key = _required(f"{prefix}_API_KEY") if require_key else ""
    project = os.getenv(f"{prefix}_PROJECT_NAME", "silverfund-local").strip()
    if not re.fullmatch(r"[\w .-]{1,128}", project, re.ASCII):
        raise ValueError("Invalid project name")
    if kind == "local_phoenix":
        return Destination(
            kind,
            collector_endpoint(
                os.getenv("PHOENIX_COLLECTOR_ENDPOINT", "http://localhost:6006")
            ),
            project,
            key,
        )
    if kind == "phoenix_cloud":
        url = _url(_required("PHOENIX_COLLECTOR_ENDPOINT"))
        path = url.path.rstrip("/")
        # Cloud spaces are routed under /s/<space>, not the dashboard root.
        if (
            url.scheme != "https"
            or url.hostname != "app.phoenix.arize.com"
            or url.port not in {None, 443}
            or not re.fullmatch(r"/s/[A-Za-z0-9_-]+(?:/v1/traces)?", path)
        ):
            raise ValueError("Copy the Phoenix Cloud space endpoint from Settings")
        if not path.endswith("/v1/traces"):
            path += "/v1/traces"
        return Destination(
            kind, urlunsplit((url.scheme, url.netloc, path, "", "")), project, key
        )
    url = _url(
        os.getenv("ARIZE_COLLECTOR_ENDPOINT", "https://otlp.arize.com/v1/traces")
    )
    if (
        url.scheme != "https"
        or url.hostname != "otlp.arize.com"
        or url.port not in {None, 443}
        or url.path.rstrip("/") not in {"", "/v1/traces"}
    ):
        raise ValueError("Invalid Arize AX HTTP collector")
    api = _url(os.getenv("ARIZE_API_ENDPOINT", "https://api.arize.com"))
    if (
        api.scheme != "https"
        or api.hostname != "api.arize.com"
        or api.port not in {None, 443}
        or api.path not in {"", "/"}
    ):
        raise ValueError("Invalid Arize AX REST endpoint")
    # Native annotations require the provider's project ID, not the trace name.
    project_id = os.getenv("ARIZE_PROJECT_ID", "").strip()
    if project_id and not re.fullmatch(r"[A-Za-z0-9_+=/.-]{1,256}", project_id):
        raise ValueError("Invalid Arize project ID")
    space = _required("ARIZE_SPACE_ID")
    return Destination(
        kind,
        urlunsplit((url.scheme, url.netloc, "/v1/traces", "", "")),
        project,
        key,
        space,
        project_id,
        urlunsplit((api.scheme, api.netloc, "", "", "")),
    )
