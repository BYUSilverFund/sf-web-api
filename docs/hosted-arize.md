# Hosted Arize tracing and feedback (prepared November 26, 2026)

The API can send its existing metadata-only OpenInference traces to **Arize AX
(US)** or **Phoenix Cloud** instead of the existing local Phoenix. Nothing is
enabled automatically. No account has been created or verified, no real content
has been uploaded, and no deployment or AWS/ingestion change is included.

## Product choice and documented interfaces

[Arize pricing](https://arize.com/pricing) currently lists AX Free as hosted SaaS
with 25,000 spans/month, 1 GB/month ingestion and 15-day retention. Check the
account's current terms before enabling export; do not select a paid tier.
Phoenix open source is free to self-host, but that does not establish the terms
of a Phoenix Cloud account. Ben must confirm hosted availability, free limits,
and retention in the selected account. This integration requires no paid plan.

The providers are **not interchangeable**:

| Destination | Trace export | Feedback |
| --- | --- | --- |
| `disabled` | None | Local SQLite only |
| `local_phoenix` | Loopback `/v1/traces`, Phoenix bearer key | Phoenix span annotations, optional |
| `arize_ax` | HTTPS `https://otlp.arize.com/v1/traces`, `arize-space-id` + `arize-api-key` headers | AX REST bearer authentication, `POST https://api.arize.com/v2/spans/annotate` |
| `phoenix_cloud` | HTTPS `https://app.phoenix.arize.com/s/<space>/v1/traces`, Phoenix bearer key | The same space prefix followed by `/v1/span_annotations?sync=true` |

These use the provider's native annotation APIs, never a synthetic feedback trace.
The existing OTel HTTP exporter and manual OpenInference spans are reused; there
is no new SDK, auto-instrumentor, Docker service, or global tracer replacement.
AX gRPC uses different headers; this integration is **HTTP/protobuf only**.

References checked:

- [AX manual instrumentation and transport-specific headers](https://arize.com/docs/ax/instrument/manual-instrumentation)
- [AX API reference](https://api.arize.com/v2/docs), `POST /v2/spans/annotate`
- [AX SDK reference implementing that REST operation](https://arize-client-python.readthedocs.io/en/v8.62.0/_modules/arize/spans/client.html#SpansClient.annotate)
- [AX human review and annotation configuration](https://arize.com/docs/ax/evaluate/human-review)
- [Phoenix Cloud endpoint construction](https://github.com/Arize-ai/phoenix/blob/main/packages/phoenix-otel/src/phoenix/otel/otel.py)
- [Phoenix annotation semantics](https://arize.com/docs/phoenix/tracing/how-to-tracing/feedback-and-annotations/capture-feedback)
- [Phoenix REST schema](https://github.com/Arize-ai/phoenix/blob/main/schemas/openapi.json)
- [Phoenix retention controls](https://arize.com/docs/phoenix/settings/data-retention)

## Create/select the account and project

1. Choose **AX Free** if using the documented free hosted product. Create/verify
   an account at Arize and select a space in which you have project and annotation
   permissions. An existing organization may have different billing and access
   rules; verify those first. Do not upgrade or create paid resources.
2. In AX Settings → API Keys, obtain the **Space ID** and create an API key. Keep
   both in the API's ignored private configuration, never in the frontend.
3. Choose a new synthetic project name such as `silverfund-synthetic`. Sending
   the first trace establishes the tracing project. After that, copy its
   **project ID** from the project settings or retrieve it using the documented
   `GET /v2/projects` API and match the project name **and space**. Do not assume
   the display name is a project ID. The REST operation requires `project_id`.
4. Before feedback export, create these annotation configs in the **same AX
   space** using Annotation Configs → New Annotation Config:

   | Config name | Type / values |
   | --- | --- |
   | `silverfund_rating` | Categorical: `thumbs_up` (1), `thumbs_down` (0) |
   | `silverfund_flag` | Categorical: `flagged` (1) |
   | `silverfund_context` | Freeform text; correlation metadata, optional redacted comment |

5. For **Phoenix Cloud instead**, confirm a free account's terms with Ben, create
   a Phoenix API key and copy the **space endpoint from Settings**, including
   `/s/<space>`. Use a dedicated synthetic project and set its retention policy.
   Do not reuse AX keys, AX space IDs, or AX annotation configs. A bare Cloud
   dashboard URL is intentionally rejected to prevent ambiguous space routing.

## Configure sf-web-api

Use the existing virtual environment/dependencies. Change only private **local**
configuration after reviewing the destination. No credentials or live settings
were changed by this preparation. The API's existing dotenv loader overrides
shell variables with file values, so reconcile the ignored `.env` explicitly.

AX tracing, initially with annotation export off:

```dotenv
APP_ENVIRONMENT=development
CHATBOT_OBSERVABILITY_ENABLED=true
CHATBOT_OBSERVABILITY_DESTINATION=arize_ax
CHATBOT_HOSTED_TELEMETRY_ENABLED=true
ARIZE_COLLECTOR_ENDPOINT=https://otlp.arize.com/v1/traces
ARIZE_SPACE_ID=<from-settings>
ARIZE_API_KEY=<private-key>
ARIZE_PROJECT_NAME=silverfund-synthetic
ARIZE_API_ENDPOINT=https://api.arize.com
ARIZE_PROJECT_ID=
CHATBOT_TRACE_CONTENT_ENABLED=false
CHATBOT_FEEDBACK_DB_PATH=/absolute/persistent/private/feedback.sqlite3
CHATBOT_FEEDBACK_EXPORT_ENABLED=false
CHATBOT_FEEDBACK_EXPORT_COMMENTS_ENABLED=false
```

Use the **existing feedback database path** to preserve current reports. SQLite
is local storage, not the portfolio database. The integration adds tables without
deleting the existing `chatbot_feedback` table or reports. Preserve and back up
that file. Its parent directory should be accessible only to the API operator;
the integration creates new directories with mode 0700 and the DB with mode 0600.

For Phoenix Cloud, change the destination to `phoenix_cloud` and use:

```dotenv
PHOENIX_COLLECTOR_ENDPOINT=https://app.phoenix.arize.com/s/<your-space>
PHOENIX_API_KEY=<phoenix-key>
PHOENIX_PROJECT_NAME=silverfund-synthetic
```

The hosted opt-in and development environment are still required. Production,
staging, missing credentials, unrecognized destinations and unsafe URLs fail
closed for telemetry, while the API remains available. Token syntax/header safety
is validated locally; actual permissions/revocation require provider responses.
Only the documented US AX hosts and Phoenix Cloud space host are supported here.
Other regions, private gateways and custom collectors need explicit review.
Hosted HTTP does not follow redirects or use environment proxies.

## Controlled synthetic verification (no real conversation, research or AWS)

Run from `sf-web-api` with `.venv` active:

```bash
python -m scripts.chatbot_telemetry check
# Only after confirming the account, destination, privacy settings and free limits:
python -m scripts.chatbot_telemetry synthetic --kind thumbs_up --send
```

`check` validates local configuration without sending. `synthetic` refuses to send
without `--send`; it makes a synthetic root span and saves a synthetic feedback
report. It never imports the API DB, invokes Bedrock, retrieves documents or runs
ingestion. It prints the synthetic request/trace/span IDs, not credentials.

Select the synthetic project in the hosted dashboard, wait for batching, and
find `observability.synthetic` with `silverfund.synthetic=true`. Match its
`silverfund.request_id` to the printed request ID. A queue flush is **not** proof
of ingestion; verify the trace in the dashboard. The script deliberately does
not claim live success from the flush alone.

For AX, obtain `ARIZE_PROJECT_ID` and create the configs above, then set
`CHATBOT_FEEDBACK_EXPORT_ENABLED=true`. Restart the API (or run the synthetic
script again). Generate fresh synthetic traces after changing project settings;
queued records are pinned to their original destination to avoid cross-project
misdelivery. Repeat with each feedback kind:

```bash
python -m scripts.chatbot_telemetry synthetic --kind thumbs_up --send
python -m scripts.chatbot_telemetry synthetic --kind thumbs_down --send
python -m scripts.chatbot_telemetry synthetic --kind flag --send
python -m scripts.chatbot_telemetry retry --send
python -m scripts.chatbot_telemetry status
```

The three commands use separate synthetic responses. For all kinds on **one**
response, use the existing authenticated frontend controls after a synthetic-only
chat exchange in an appropriately isolated test environment; preserve its request
ID. No authentication bypass or debug route is introduced. Do not submit real
Silver Fund questions or research as part of this hosted validation.

To test optional comments, explicitly enable
`CHATBOT_FEEDBACK_EXPORT_COMMENTS_ENABLED=true` with synthetic comments only.
The flag synthetic command includes a fixed synthetic review note. Known keys,
bearer tokens and other credential patterns use the existing redactor, and the
exported comment is bounded. Keep this flag off for normal use until privacy
review; redaction is not a general PII or private-research scrubber.

In AX, inspect the root span's native `silverfund_rating` or `silverfund_flag` and
`silverfund_context`. In Phoenix, inspect the root's HUMAN annotation and metadata.
Match **request ID, trace ID, span ID and feedback ID** with SQLite/the synthetic
output. A delivered outbox entry means AX returned **202 Accepted** or Phoenix
returned **200 with an inserted annotation ID**; dashboard visibility can lag.
Authentication errors, missing projects/configs, absent/expired spans and malformed
acknowledgments stay pending. Confirm both the acknowledgment and dashboard link.

## Correlation, retries and review semantics

The authenticated feedback request/receipt contract is unchanged. `status=saved`
means **saved locally**, never delivered to Arize. Existing browser controls need
no changes, and no provider keys reach the frontend.

While the real chat generator is advanced, the backend saves the root span/trace
IDs against its generated request ID, canonical fund, destination and a hash of
the authenticated issuer/subject. Feedback must match that server-owned link and
submitter. Client trace/span IDs are not accepted. Older or untraced responses
remain locally reviewable but cannot be correlated retroactively and are not
exported. A trace export failure does not manufacture a replacement trace.

Local feedback and its sanitized outbox entry commit atomically. A separate
lifespan-owned thread drains the outbox, one item per poll; neither API responses
nor SSE events wait for an HTTP annotation request. Retries start after 5 seconds
and back off to one hour without discarding the report. A 60-second lease permits
recovery after process failure, and per-span FIFO prevents an older retry from
overwriting newer ratings. Changing destinations pauses old pending records;
restoring their original configuration resumes them. Key rotation works without
changing the destination identity. `retry --send` is an explicit operator retry
of **due** entries, not an immediate override of backoff. `status` is read-only.
No new public feedback listing/administration route is exposed.

Delivery is **at least once**: a provider may accept a request before the network
fails. Phoenix upserts by span/name/feedback-ID identifier. AX upserts by
span/config name: the latest rating/context overwrites the earlier hosted value;
flag and rating use separate configs, but the context shows the latest event.
AX does not get Phoenix's per-submission identifier semantics. All individual
reports and original comments remain in SQLite regardless of hosted retention.
The local review status stays `unreviewed` until the existing review workflow
changes it; export is not a judgment of correctness or permission to edit data.

Traces remain best effort with the existing bounded batch queue (512 spans,
64-span batches, 2-second exporter timeout). Feedback is durably retried, but
failed/dropped traces or provider retention expiry can leave feedback without a
hosted span indefinitely. Inspect pending counts, `last_error`, attempts and
provider retention; do not delete the local store to clear a backlog. There is no
automatic backfill of old feedback or old traces. A multi-instance/cloud deployment
would need persistent storage, retention/monitoring and concurrency review first.

## Privacy: data leaving AWS when explicitly enabled

Exported traces contain operation names/kinds, random trace/span and request IDs,
canonical selected fund, safe tool/model identifiers, source counts/citation
numbers, token usage, estimated costs where known, duration and error class/status.
Existing embedding/retrieval/Bedrock/tool span parentage remains intact. No new
model, retrieval or financial query runs for observability.

Hosted traces **always suppress full Q&A**, even if the local content flag is
true. Prompts, tool arguments/results, SQL/raw portfolio results, source excerpts,
document names/files, embeddings, Cognito claims/headers/tokens and AWS credentials
are not exported. Local Phoenix's opt-in, bounded/redacted Q&A behavior is
preserved. Native feedback contains kind/score/reason, random correlation IDs and
canonical fund; only the separate comments opt-in adds redacted free text. Reporter
identity/hash and the local question/answer/source/context snapshots stay local.
Never add automatic payload instrumentation without another privacy review.

Verify account access controls, API-key permissions, data residency and retention
before any non-synthetic use. Phoenix's self-hosted default retention is not a
promise about Phoenix Cloud. AX Free's advertised trace retention is not an
independent long-term feedback archive. Hosted account/API access, free-tier
annotation availability, actual retention and dashboard persistence remain
unverified without credentials. This implementation refuses export in production;
no production settings were enabled or deployment secrets changed.

## Return to local Phoenix / disable

To return to the existing Docker service, leave its volume alone and set:

```dotenv
CHATBOT_OBSERVABILITY_DESTINATION=local_phoenix
CHATBOT_HOSTED_TELEMETRY_ENABLED=false
PHOENIX_COLLECTOR_ENDPOINT=http://localhost:6006
PHOENIX_PROJECT_NAME=silverfund-local
PHOENIX_API_KEY=<existing-local-key>
CHATBOT_FEEDBACK_EXPORT_ENABLED=false
```

Restart `uvicorn app.main:app --reload --env-file .env` with the existing AWS and
Cognito configuration. Hosted pending reports remain on disk; they are not sent
to local Phoenix. To stop all tracing, set `CHATBOT_OBSERVABILITY_ENABLED=false`
or destination `disabled`. Existing reports, traces and local volumes are retained.

## Reading root-only traces and private feedback

Scope/clarification guards and direct holdings responses can legitimately skip
retrieval and generation. A research guard after PostgreSQL retrieval retains
embedding/retrieval spans but skips generation. Local-file retrieval emits a
`chatbot.retrieval` child with the same request trace ID, its request span as
parent, and only source count/data-source metadata. Questions, research excerpts,
document paths and exceptions are not attached to that span.

Early returns record terminal outcomes instead of leaving
`research.outcome=started`. Additional allowlisted reasons are `period_required`,
`holdings_unavailable`, `portfolio_unavailable` and `model_disabled`; an empty
local result uses `no_sources`. `research.path=model` means a generation path was
entered, including `model_rejected` when a generated response was replaced by a
guarded fallback. It does not mean the model answer was shown or verified.
PostgreSQL retrieval, trace IDs, context activation and hosted transport are
unchanged. Use a full trace and its parent IDs to distinguish absent work from
a span-list filter; root rows alone do not establish missing children.

Flag explanations are accepted by the authenticated API and retained verbatim
in private SQLite `payload_json` (up to 2,000 characters, file mode `0600`). Hosted
annotations use a separate metadata allowlist and omit comments by default at
both enqueue and send time. Keep `CHATBOT_FEEDBACK_EXPORT_COMMENTS_ENABLED` off.
The admin review dashboard should read the durable application store through an
admin-authorized API with audit logging and backups. The private review exporter
is an operator tool, not an admin authorization boundary. These tracing changes
do not alter feedback persistence, pending outbox entries or annotation payloads.

## Credential handling and test isolation

Never print keys, environment dumps, request headers or raw provider errors to
investigate a credential exposure. Inspect key references by variable name and
scan suspected files/logs in memory, reporting only presence and location. A key
shown in test failure output is exposed even if it never entered Git. Review
access to retained session transcripts and shared output; do not copy the key
into an issue, PR, command argument or rotation report.

Rotation is an operator action requiring separate approval:

1. Identify the affected key in Arize **Settings / API Keys** by its metadata and
   the application's `ARIZE_API_KEY` reference. Inventory every development
   consumer, including ignored environment files and running services.
2. Create a replacement service key scoped to the same development space, with
   the permissions required for existing trace ingestion and annotations. Keep
   the old key valid during this short transition. Arize also supports a key
   refresh with a grace period; a refresh without one invalidates it immediately.
3. Save the new value directly in the approved secret source/private environment
   editor. Update all consumers without printing it or putting it in shell
   history. Preserve project/space IDs, endpoints, export flags and SQLite paths.
4. Restart only the authorized development consumers so their exporters and
   dispatchers use the new key. Keep the existing SQLite store and outbox intact.
5. Verify a synthetic trace and, only where feedback export is already enabled,
   a synthetic annotation on its recorded root span. Check a real provider
   acknowledgment/receipt; queue flushing alone does not prove ingestion. Do not
   enable comment export or replay private feedback for this check.
6. Once every consumer is verified, revoke the exposed key, confirm it is rejected
   and the replacement still works, and review relevant key-access activity.

See the official [Arize key-management guidance](https://github.com/Arize-ai/arize-skills/blob/main/skills/arize-admin/SKILL.md)
for scope and refresh/revocation semantics. No rotation is performed by tests.

`tests/conftest.py` disables dotenv loading and clears inherited telemetry,
feedback and local-research settings **before application imports**. Application
DB/auth/AWS settings use synthetic test values. Tests opt into mocked telemetry
and temporary feedback stores individually. No developer `.env` or live service
key is needed. A subprocess regression deliberately fails an exporter assertion
and checks that inherited/dotenv credential sentinels never reach its output.

## Offline tests

```bash
.venv/bin/pytest -o addopts='' tests/services/test_hosted_telemetry.py \
  tests/services/test_chatbot_observability.py tests/services/test_chatbot_trace_content.py \
  tests/routes/test_chatbot_feedback.py tests/routes/test_chatbot.py -q
.venv/bin/ruff check app/telemetry_destination.py app/observability.py \
  app/services/feedback_delivery.py app/services/chatbot_feedback.py \
  app/routers/chatbot.py scripts/chatbot_telemetry.py tests/services/test_hosted_telemetry.py
```

Tests use in-memory exporters, mock HTTP and temporary SQLite. They exercise
provider-specific payloads/acknowledgments, correlation/ownership, outage/retry,
leases, duplicates, ordering, comments/redaction, disabled/production gates and
the unchanged authenticated API. No live Arize, AWS or production DB is required.

Validation for this preparation: the full API suite passed **475 tests**, with
**8 existing opt-in tests skipped** (including database-connected checks).
`ruff check app tests scripts`, Ruff formatting for the seven changed Python
files, and diff whitespace checks passed. All hosted transports were mocked;
there is no claim of live provider ingestion, annotation entitlement or dashboard
verification. Existing unrelated working-tree changes were preserved.

## HTTP 422 validation diagnostics (December 8, 2026)

The development audit established that saving, queueing and server-owned span
correlation succeeded, but AX rejected the annotation POST with HTTP 422. The
specific rejected field was not retained by the previous exporter. No payload
change is justified from that status alone.

The payload was compared with the current public
[Arize v2 schema](https://api.arize.com/v2/spec.yaml):

| Field | Exporter contract |
| --- | --- |
| Envelope | `project_id`, `granularity`, `annotations`; no Phoenix `data` wrapper |
| `record_id` | Server-recorded 16-character hexadecimal span ID, not trace/request ID |
| `granularity` | `SPAN`, a supported enum value |
| `values` | Array containing named rating/flag and context values |
| Rating | `silverfund_rating`, `thumbs_up`/1 or `thumbs_down`/0 |
| Flag | `silverfund_flag`, `flagged`/1 |
| Context | `silverfund_context` with a bounded text value |
| Timestamps | Optional `start_time`/`end_time` omitted; provider lookup defaults apply |

The current schema permits the exported structure. This does not prove that a
particular request passes all server-side validation. No annotation was sent to
verify acceptance, and the root cause of the original 422 remains unverified.

On HTTP 422 the exporter now reads at most 8,193 bytes and accepts diagnostics
only from a JSON document of at most 8,192 bytes. It retains at most four distinct
allowlisted schema field locations and validation codes from structured `errors`
or `detail` lists. Numeric array indices become `[]`. Arbitrary field names,
unknown codes, messages, inputs, context, URLs, title, instance, credentials and
response bodies are never logged. Diagnostic parsing failures retain the original
HTTP status and retry behavior. Other HTTP error bodies are not read.

Example safe application log:

```text
Feedback annotation delivery deferred (http_422); validation=body.annotations[].values[].label:literal_error
```

The outbox `last_error` remains `http_422` for compatibility; diagnostic field/code
pairs are in application logs only. Existing feedback, target pinning, leases,
FIFO ordering and automatic backoff are unchanged. No migration or queue reset is
needed. Do not manually replay feedback to obtain diagnostics.

Arize's documented RFC 9457 Problem Details schema may contain only human-readable
`detail`, with no structured field/code list. In that case, malformed JSON,
oversized responses, or unknown diagnostic shapes, the log reports
`validation=unavailable`. Free text is deliberately not echoed or interpreted.
If no structured diagnostics arrive on an ordinary automatic retry, obtain the
specific validation reason through the provider's support process; do not guess a
payload fix or relax the privacy allowlists.

The follow-up [feedback reliability plan](feedback-reliability.md) adds recognition
of AX's documented top-level 422 `error_code` and strict field-name templates,
and describes verified online backups and an approval-gated storage migration.
It does not change live storage, reset queues or deploy the diagnostics.
