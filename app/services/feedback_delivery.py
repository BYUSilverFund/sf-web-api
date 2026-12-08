"""Durable, metadata-only annotation outbox, separate from the portfolio DB.

Saving local feedback and enqueueing are one SQLite transaction. Delivery happens
on a lifespan-owned thread, with leases and at-least-once, idempotent retries.
No HTTP call occurs in the feedback or SSE response path.
"""

from contextlib import closing
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

from app.telemetry_destination import configured, enabled
from app.trace_content import _known_secrets, _redact_and_bound

logger = logging.getLogger(__name__)
SCHEMAS = (
    """CREATE TABLE IF NOT EXISTS chatbot_trace_links (
        request_id TEXT PRIMARY KEY, reporter_key TEXT NOT NULL,
        trace_id TEXT NOT NULL, span_id TEXT NOT NULL, fund TEXT,
        target TEXT NOT NULL, created_at REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS chatbot_feedback_outbox (
        feedback_id TEXT PRIMARY KEY, target TEXT NOT NULL,
        span_id TEXT NOT NULL, payload_json TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
        next_attempt_at REAL NOT NULL, lease_until REAL NOT NULL DEFAULT 0,
        lease_token TEXT, delivered_at REAL, last_error TEXT)""",
    """CREATE INDEX IF NOT EXISTS chatbot_feedback_outbox_due
        ON chatbot_feedback_outbox(target, state, next_attempt_at)""",
)


def reporter_key(subject, issuer):
    return hashlib.sha256(json.dumps([issuer, subject]).encode()).hexdigest()


def schemas(connection):
    for sql in SCHEMAS:
        connection.execute(sql)


def storage_path():
    raw = os.getenv("CHATBOT_FEEDBACK_DB_PATH", "")
    path = Path(raw)
    return path if raw and "\x00" not in raw and path.is_absolute() else None


def record_link(request_id, subject, issuer, trace_id, span_id, fund, destination):
    """Server-owned correlation; never trust client-supplied span or trace IDs."""
    path = storage_path()
    if path is None or not subject or not issuer:
        return
    if (
        not re.fullmatch(r"[0-9a-f]{32}", trace_id)
        or int(trace_id, 16) == 0
        or not re.fullmatch(r"[0-9a-f]{16}", span_id)
        or int(span_id, 16) == 0
    ):
        return
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=1)) as db, db:
            path.chmod(0o600)
            schemas(db)
            db.execute(
                "INSERT OR IGNORE INTO chatbot_trace_links VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    request_id,
                    reporter_key(subject, issuer),
                    trace_id,
                    span_id,
                    fund,
                    destination.target,
                    time.time(),
                ),
            )
    except Exception:
        # A missing link prevents export, but never fails chat or leaks contents.
        logger.warning("Feedback trace correlation could not be saved")


def enqueue(db, payload, feedback_id, reporter):
    """Called inside the existing local save transaction; no network or identity export."""
    schemas(db)
    if not enabled("CHATBOT_FEEDBACK_EXPORT_ENABLED"):
        return
    row = db.execute(
        "SELECT trace_id, span_id, fund, target FROM chatbot_trace_links "
        "WHERE request_id = ? AND reporter_key = ?",
        (payload["requestId"], reporter),
    ).fetchone()
    if row is None:
        # Old/untraced requests still save locally. Never guess IDs or create a trace.
        return
    trace_id, span_id, fund, target = row
    # Explicit allowlist: no Q&A, sources, resolved questions, context, user IDs.
    data = {
        "feedback_id": feedback_id,
        "request_id": payload["requestId"],
        "trace_id": trace_id,
        "span_id": span_id,
        "fund": fund,
        "kind": payload["kind"],
        "reason": payload.get("reason", "other"),
    }
    if enabled("CHATBOT_FEEDBACK_EXPORT_COMMENTS_ENABLED") and payload.get("comment"):
        data["comment"] = _redact_and_bound(payload["comment"], 800, _known_secrets())[
            0
        ]
    db.execute(
        "INSERT OR IGNORE INTO chatbot_feedback_outbox "
        "(feedback_id, target, span_id, payload_json, next_attempt_at) VALUES (?, ?, ?, ?, ?)",
        (feedback_id, target, span_id, json.dumps(data), time.time()),
    )


# Provider strings are untrusted, including field names and validation codes.
_VALIDATION_CODES = frozenset(
    {
        "missing",
        "extra_forbidden",
        "string_type",
        "string_too_short",
        "string_too_long",
        "string_pattern_mismatch",
        "literal_error",
        "enum",
        "list_type",
        "dict_type",
        "model_type",
        "float_type",
        "float_parsing",
        "int_type",
        "int_parsing",
        "finite_number",
        "greater_than",
        "greater_than_equal",
        "less_than",
        "less_than_equal",
        "too_short",
        "too_long",
        "value_error",
        "type_error",
        "invalid_type",
        "invalid_value",
        "required",
        "invalid_enum_value",
        "invalid_format",
        "invalid_length",
        "unprocessable_entity",
        "MISSING_REQUIRED_FIELD",
        "INVALID_FIELD_VALUE",
        "INVALID_ENUM_VALUE",
        "field_mentioned",
        "hint_required",
        "hint_enum",
        "hint_range",
        "hint_type",
        "hint_not_found",
        "hint_length",
        "hint_conflicting_fields",
    }
)
_VALIDATION_LOCATION = re.compile(
    r"(?:body|(?:body\.)?(?:project_id|granularity|start_time|end_time|annotations"
    r"(?:\[\](?:\.(?:record_id|values(?:\[\](?:\.(?:name|label|score|text))?)?))?)?))"
)
_MAX_ERROR_BYTES = 8192
_MAX_VALIDATION_ISSUES = 4


def _validation_location(value):
    """Accept only schema paths; suppress arbitrary keys, indices and identifiers."""
    if isinstance(value, list) and len(value) <= 9:
        parts = []
        for part in value:
            if type(part) is int and 0 <= part <= 1000:
                parts.append("[]")
            elif isinstance(part, str) and part in {
                "body",
                "project_id",
                "granularity",
                "start_time",
                "end_time",
                "annotations",
                "record_id",
                "values",
                "name",
                "label",
                "score",
                "text",
            }:
                parts.append(("." if parts else "") + part)
            else:
                return None
        value = "".join(parts)
    if not isinstance(value, str) or len(value) > 96:
        return None
    # Support structured RFC problem extensions using JSON Pointer or dotted paths.
    value = value.removeprefix("/").replace("/", ".")
    value = re.sub(
        r"\[(?:0|[1-9][0-9]{0,2})\]|\.(?:0|[1-9][0-9]{0,2})(?=\.|$)", "[]", value
    )
    return value if _VALIDATION_LOCATION.fullmatch(value) else None


def _safe_validation_issues(issues):
    safe = []
    if not isinstance(issues, (list, tuple)):
        return ()
    for issue in issues[:16]:
        if not isinstance(issue, dict):
            continue
        location = _validation_location(
            issue.get("loc", issue.get("field", issue.get("path")))
        )
        code = issue.get("type", issue.get("code"))
        if location and isinstance(code, str) and code in _VALIDATION_CODES:
            item = (location, code)
            if item not in safe:
                safe.append(item)
            if len(safe) == _MAX_VALIDATION_ISSUES:
                break
    return tuple(safe)


# Fixed-vocabulary hints are observations of provider prose, not confirmed causes.
# Never interpolate any portion of that prose into logs.
_PROBLEM_FIELDS = {
    "project_id": "body.project_id",
    "granularity": "body.granularity",
    "start_time": "body.start_time",
    "end_time": "body.end_time",
    "record_id": "body.annotations[].record_id",
    "name": "body.annotations[].values[].name",
    "label": "body.annotations[].values[].label",
    "score": "body.annotations[].values[].score",
    "text": "body.annotations[].values[].text",
}
_PROBLEM_HINTS = {
    "hint_required": r"\b(?:required|missing|non-empty)\b",
    "hint_enum": r"\b(?:enum|allowed values|allowed labels)\b",
    "hint_range": r"\b(?:range|window|future|exceed.{0,12}days)\b",
    "hint_type": r"\b(?:wrong type|must be|not supported|incompatible)\b",
    "hint_not_found": r"\b(?:not found|does not exist|unknown config)\b",
    "hint_length": r"\b(?:too long|length|characters|size limit)\b",
    "hint_conflicting_fields": r"\bmutually exclusive\b",
}


def _problem_detail_hints(detail):
    issues = []
    for code, pattern in _PROBLEM_HINTS.items():
        if re.search(pattern, detail, re.IGNORECASE):
            issues.append(("body", code))
            break  # Leave room for field mentions in the four-item budget.
    for field, location in _PROBLEM_FIELDS.items():
        if re.search(r"(?<![\w])" + field + r"(?![\w])", detail):
            issues.append((location, "field_mentioned"))
    return issues


def _validation_issues(raw):
    """Never retain messages, inputs, context, response URLs or raw problem details."""
    if not isinstance(raw, bytes) or len(raw) > _MAX_ERROR_BYTES:
        return ()
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return ()
    if not isinstance(data, dict):
        return ()
    structured = _safe_validation_issues(data.get("errors", data.get("detail")))
    if structured:
        return structured
    # AX documents RFC 9457 with a top-level machine error_code, rather than
    # FastAPI's detail list. Never echo its title/detail/instance/type strings.
    code = data.get("error_code")
    if not isinstance(code, str) or code not in {
        "MISSING_REQUIRED_FIELD",
        "INVALID_FIELD_VALUE",
        "INVALID_ENUM_VALUE",
    }:
        minimal_problem = (
            type(data.get("status")) is int
            and data["status"] == 422
            and data.get("title") == "Unprocessable Entity"
        )
        if minimal_problem or data.get("type") in (
            "https://arize.com/docs/ax/rest-reference/errors#validation-error",
            "https://arize.com/docs/ax/rest-reference/errors#unprocessable-entity",
        ):
            code = "unprocessable_entity"
        else:
            return ()
    location = "body"  # A known reason does not imply a known rejected field.
    detail = data.get("detail")
    if isinstance(detail, str):
        # Only the documented explicit field-name template. Capture no values or
        # prose, and require the field to pass the existing schema-path allowlist.
        match = re.match(r"The ['\"]([^'\"]{1,96})['\"] field\b", detail)
        if match:
            field = _validation_location(match.group(1))
            if field:
                location = field if field.startswith("body") else "body." + field
    issues = [(location, code)]
    if (
        location == "body"
        and code == "unprocessable_entity"
        and isinstance(detail, str)
    ):
        # Explicitly marked hints: never imply a field was definitively rejected.
        issues.extend(_problem_detail_hints(detail))
    return tuple(issues[:_MAX_VALIDATION_ISSUES])


class DeliveryError(RuntimeError):
    """Machine status plus allowlisted validation locations/codes, never raw text."""

    def __init__(self, code, *, validation=()):
        super().__init__(code)
        self.validation = _safe_validation_issues(validation)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _post(url, key, body):
    request = Request(
        url,
        data=json.dumps(body, allow_nan=False).encode(),
        method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    # Never forward keys through redirects or implicit environment proxies.
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(request, timeout=3) as response:
            return response.status, response.read(65537)
    except HTTPError as error:
        code = error.code
        validation = ()
        try:
            if code == 422:
                try:
                    raw = error.read(_MAX_ERROR_BYTES + 1)
                    validation = _validation_issues(raw)
                except Exception:
                    # Diagnostic failures must not replace the HTTP status/retry.
                    pass
        finally:
            error.close()
        raise DeliveryError(
            f"http_{code}",
            validation=[{"loc": loc, "type": kind} for loc, kind in validation],
        ) from None
    except Exception:
        raise DeliveryError("transport_error") from None


def send_annotations(destination, data):
    """Use the separate native AX and Phoenix APIs; require a provider acknowledgment."""
    data = dict(data)
    if not enabled("CHATBOT_FEEDBACK_EXPORT_COMMENTS_ENABLED"):
        data.pop("comment", None)
    elif "comment" in data:
        # Reapply current secret redaction, including keys rotated since enqueue.
        data["comment"] = _redact_and_bound(data["comment"], 800, _known_secrets())[0]
    is_flag = data["kind"] == "flag"
    name = "silverfund_flag" if is_flag else "silverfund_rating"
    score = 0 if data["kind"] == "thumbs_down" else 1
    label = "flagged" if is_flag else data["kind"]
    if destination.kind == "arize_ax":
        if not destination.project_id:
            raise DeliveryError("project_id_required")
        # AX annotations upsert per name + span (no Phoenix identifier support).
        # Correlation/context fits the documented 1,500-character text limit.
        context = json.dumps(data, ensure_ascii=True, separators=(",", ":"))
        # Unicode escaping can expand a comment: shorten only the optional comment.
        while len(context) > 1500 and data.get("comment"):
            data["comment"] = data["comment"][: len(data["comment"]) // 2]
            context = json.dumps(data, ensure_ascii=True, separators=(",", ":"))
        status, _ = _post(
            destination.api_endpoint + "/v2/spans/annotate",
            destination.key,
            {
                "project_id": destination.project_id,
                "granularity": "SPAN",
                "annotations": [
                    {
                        "record_id": data["span_id"],
                        "values": [
                            # AX categorical configs already map labels to scores.
                            # Use the documented label-only input; keep Phoenix's
                            # independent numeric result in its own branch below.
                            {"name": name, "label": label},
                            {"name": "silverfund_context", "text": context},
                        ],
                    }
                ],
            },
        )
        if status != 202:
            raise DeliveryError("unexpected_ack")
    else:
        base = destination.endpoint.removesuffix("/v1/traces")
        status, raw = _post(
            base + "/v1/span_annotations?sync=true",
            destination.key,
            {
                "data": [
                    {
                        "span_id": data["span_id"],
                        "name": name,
                        "annotator_kind": "HUMAN",
                        "identifier": data["feedback_id"],
                        "result": {
                            "label": label,
                            "score": score,
                            "explanation": data.get("comment", ""),
                        },
                        "metadata": {k: v for k, v in data.items() if k != "comment"},
                    }
                ]
            },
        )
        try:
            inserted = json.loads(raw)["data"]
            acknowledged = (
                isinstance(inserted, list)
                and len(inserted) == 1
                and isinstance(inserted[0]["id"], str)
                and bool(inserted[0]["id"].strip())
            )
        except (ValueError, TypeError, KeyError, IndexError):
            acknowledged = False
        if status != 200 or not acknowledged:
            raise DeliveryError("unexpected_ack")


def deliver_due(destination, *, sender=send_annotations, now=None, limit=10):
    """Claim one row at a time; leases survive crashes and prevent concurrent sends.

    Preserve per-span FIFO ordering for AX's last-value upsert semantics. A failed
    earlier report blocks later reports on that span, not other spans.
    """
    if not enabled("CHATBOT_FEEDBACK_EXPORT_ENABLED"):
        return 0
    try:
        current = configured()
    except ValueError:
        return 0
    if current is None or current.target != destination.target:
        return 0
    # Use current credentials after key rotation, never credentials from an outbox.
    destination = current
    path = storage_path()
    if path is None or not path.is_file():
        return 0
    delivered = 0
    for _ in range(limit):
        clock = time.time() if now is None else now
        token = str(uuid4())
        with closing(sqlite3.connect(path, timeout=1)) as db, db:
            schemas(db)
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """SELECT o.feedback_id, o.payload_json, o.attempts
                FROM chatbot_feedback_outbox o
                WHERE o.target = ? AND o.state = 'pending'
                  AND o.next_attempt_at <= ? AND o.lease_until <= ?
                  AND NOT EXISTS (
                    SELECT 1 FROM chatbot_feedback_outbox prior
                    WHERE prior.target = o.target AND prior.span_id = o.span_id
                      AND prior.state = 'pending' AND prior.rowid < o.rowid)
                ORDER BY o.rowid LIMIT 1""",
                (destination.target, clock, clock),
            ).fetchone()
            if row is None:
                break
            feedback_id, serialized, attempts = row
            db.execute(
                "UPDATE chatbot_feedback_outbox SET lease_until=?, lease_token=?, "
                "attempts=attempts+1 WHERE feedback_id=?",
                (clock + 60, token, feedback_id),
            )
        error = None
        validation = ()
        try:
            sender(destination, json.loads(serialized))
        except DeliveryError as failure:
            error = (
                str(failure)
                if re.fullmatch(
                    r"(?:http_[0-9]{3}|project_id_required|unexpected_ack|transport_error)",
                    str(failure),
                )
                else "delivery_error"
            )
            if error == "http_422":
                validation = _safe_validation_issues(
                    [{"loc": loc, "type": code} for loc, code in failure.validation]
                )
        except Exception:
            error = "delivery_error"
        with closing(sqlite3.connect(path, timeout=1)) as db, db:
            if error:
                db.execute(
                    "UPDATE chatbot_feedback_outbox SET lease_until=0, lease_token=NULL, "
                    "next_attempt_at=?, last_error=? WHERE feedback_id=? AND lease_token=?",
                    (
                        clock + min(3600, 5 * 2 ** min(attempts, 10)),
                        error,
                        feedback_id,
                        token,
                    ),
                )
                if error == "http_422":
                    logger.warning(
                        "Feedback annotation delivery deferred (%s); validation=%s",
                        error,
                        ",".join(f"{loc}:{code}" for loc, code in validation)
                        or "unavailable",
                    )
                else:
                    logger.warning("Feedback annotation delivery deferred (%s)", error)
            else:
                db.execute(
                    "UPDATE chatbot_feedback_outbox SET state='delivered', delivered_at=?, "
                    "lease_until=0, lease_token=NULL, last_error=NULL "
                    "WHERE feedback_id=? AND lease_token=?",
                    (clock, feedback_id, token),
                )
                delivered += 1
    return delivered


class Dispatcher:
    def __init__(self, destination):
        self.destination = destination
        self.stop_event = threading.Event()
        self.thread = threading.Thread(
            target=self.run, name="chatbot-feedback", daemon=True
        )

    def start(self):
        self.thread.start()

    def run(self):
        while not self.stop_event.wait(1):
            try:
                deliver_due(self.destination, limit=1)
            except Exception:
                logger.warning("Feedback outbox unavailable; pending reports retained")

    def stop(self):
        self.stop_event.set()
        self.thread.join(timeout=6)
