# Research answer safeguards and feedback

These changes live in `sf-web-api`, the existing chatbot runtime. They do not
create a second runtime, change ingestion or fund ownership, deploy the website,
or apply database migrations.

## Research answers

Target-price questions use a deterministic evidence path before model generation:

- Retrieval searches indexed `target price` / `price target` statements across
  documents, preserving the existing fund filter. Up to 32 candidate chunks are
  ordered across documents, with semantic distance within each document. This is
  a read-only query over the existing tables; general PDF retrieval is unchanged.
- The existing 24,000-character context budget still applies. Complete target
  chunks are retained when they fit. Omitted candidates and truncated excerpts
  produce an explicit completeness warning.
- Primary ticker metadata takes precedence over incidental peer mentions. An
  explicit ticker in a filename is a fallback when primary ticker metadata is
  absent. Unmatched company attribution causes abstention. Prefer canonical ticker
  metadata; this is not a general company-name/entity resolver.
- Literal target statements become a source table containing company, value,
  currency, role, horizon, available document date and exact citation. Roles
  distinguish Street/consensus, an explicitly labeled fund view, the document
  author's target, valuation scenarios/method estimates, historical estimates
  and unattributed research targets. Current market prices are not target claims.
- Different values for the same company/role/horizon/currency are reported as
  potentially conflicting. Every supported variant keeps its provenance; the
  service does not choose a newest or preferred target. Different companies,
  horizons and roles are not collapsed into a single target.
- The literal `$` symbol does not establish USD. Missing dates, currency identity,
  horizons and authorship remain explicit. Metadata dates must be valid ISO dates;
  dates parsed from filenames are labeled `(filename)`, not valuation as-of dates.
- XLS/XLSX/XLSM excerpts and worksheet references cannot establish verified target
  values. Formulas and cached workbook results are not evaluated or certified.
- Negated targets are rejected; hypothetical examples remain scenarios. Parsing
  is conservative and supports explicit dollar/USD target statements. Other
  currencies, complex layouts/prose and unlabeled numbers need additional
  reviewed extraction; the service may abstain rather than infer their meaning.

This path does not call Bedrock and does not expose model-written partial claims.
It produces a table of research assertions, not an investment recommendation or
verification that the underlying financial analysis is correct. It cannot find a
conflict in unindexed documents or evidence omitted by retrieval limits.

Research questions with no usable company-matched evidence receive a deterministic
insufficient-evidence answer. A bare thesis heading does not establish thesis
points. Missing research never establishes that a ticker is invalid, absent from
a fund's holdings, or ineligible for portfolio tools. Portfolio, holdings,
cost-basis, trade and dividend questions retain the existing database-tool path.
Supported thesis/general document answers continue to use the existing model
runtime, with stronger evidence/attribution instructions. This is not a universal
semantic verifier for all free-form model answers.

Slide, worksheet/row and Word block references are formatted explicitly when
provided. Existing PDF page citations keep their format. Only the filtered sources
actually supplied to the answer are returned in `sources` / `answerContexts`.

## Regression testing

The original questions are saved as regression cases:

- `What is our target price for CELH?`
- `What target prices appear in APH research?`
- `What is our target price for $NOTINCATALOG?`
- `Which document contains the investment thesis for APH?` without usable evidence.

Checked-in tests use synthetic research, including conflicts, Street versus fund
views, scenarios, historical values, malformed/negated targets, missing evidence,
wrong-company matches, fund-scoped SQL, source references and SSE behavior. They
fail if guarded paths attempt model or portfolio-database calls. Real private
research remains in ignored local artifacts.

```bash
.venv/bin/pytest tests/services/test_chatbot_research.py \
  tests/routes/test_chatbot_feedback.py tests/unit/test_abuse_protection.py --no-cov

# Optional actual local evidence; no AWS or DB calls are permitted by these tests.
CHATBOT_RESEARCH_CASES_PATH="$PWD/.local-chatbot/research-cases.json" \
  .venv/bin/pytest tests/services/test_chatbot_local_research.py --no-cov

.venv/bin/pytest --no-cov
.venv/bin/ruff check .
```

The optional private JSON is an array of `id`, `question`, `fund`, `sources`,
`expected_fragments` and `forbidden_fragments`. Expected behavior must come from
source review. In the development workspace, the real failing source snapshots
were saved there and replayed through both the service and the actual API/SSE
route with model/database boundaries blocked. The optional test skips when the
path is unset. Production PostgreSQL integration tests remain explicitly opt-in.

## Ratings and flag API

`POST /chat/feedback` uses the existing Cognito authentication dependency. It saves
only explicitly submitted reports, not every chat turn. Configure an absolute path
to a private local SQLite file for development:

```bash
export CHATBOT_FEEDBACK_DB_PATH="$PWD/.feedback/feedback.sqlite3"
# Start the API using the existing local startup command.
```

No feedback configuration means HTTP 503, not a fake saved acknowledgement. The
store is separate from the financial database. Its directory/file are created
with private permissions; SQLite connections are closed after each transaction.
Storage failures return a generic retryable 503 without logging private content.

Example request body (synthetic content):

```json
{
  "submissionId": "7ab2a5bf-0428-43df-8b04-fb46c6e11a34",
  "requestId": "e2f379c1-b85e-4167-a21c-30e46908aa9f",
  "kind": "flag",
  "reason": "conflicting_targets",
  "question": "What is our target price for EXAMPLE?",
  "answer": "The displayed answer being reported.",
  "fund": "grad",
  "sources": [],
  "comment": "The response omitted a conflicting research target."
}
```

`kind` is `thumbs_up`, `thumbs_down` or `flag`. Supported reasons are
`incorrect_financial_information`, `conflicting_targets`, `incorrect_attribution`,
`unsupported_answer`, `incorrect_citation`, or `other` (default). Preserve the
original question, displayed answer, selected fund, source snapshots and the
stream's `meta.requestId`. All Funds normalizes to null, as in chat.

The response contains `feedbackId`, `status: saved`, `reviewStatus: unreviewed`, and
`snapshotOrigin: client_reported`. A client retry must reuse its `submissionId`:
identical retries return the same feedback ID; changing the report under that ID
returns 409. Submitter identity is derived from verified claims, stored as a hash,
and cannot be supplied in the request. There is no public feedback-list endpoint.
The client snapshot is **not** claimed to be a server-authenticated transcript.

Payload limits: question 4,000 characters; answer 32,000; comment 2,000; at most 32
source objects and 60,000 serialized source characters. The existing total HTTP
body limit also applies (default 65,536 bytes). Feedback has a separate process-local
rate/concurrency bucket, default 30 requests/minute and four concurrent requests,
configured with `CHATBOT_FEEDBACK_REQUESTS_PER_MINUTE` and
`CHATBOT_FEEDBACK_MAX_CONCURRENT_REQUESTS`.

The frontend now wires thumbs-up and thumbs-down to `thumbs_up` / `thumbs_down`,
and its optional-explanation flag form to `flag`. It uses the current bearer token
and displays success only for a saved response. Submission IDs remain stable on
retry. See the [frontend guide](../../sf-web-app/docs/chatbot-feedback.md).
Existing local stores are upgraded transactionally to accept positive ratings;
previous reports and review states are retained. The export includes feedback kind
and original request/submission IDs.

## Review and retest feedback

```bash
.venv/bin/python -m scripts.export_chatbot_feedback \
  --db "$CHATBOT_FEEDBACK_DB_PATH" \
  --output .local-chatbot/feedback-review.json
```

The exporter opens SQLite read-only and only writes under ignored
`.local-chatbot/`. It retains the reported question/answer/sources and reason,
marks `review_required: true`, and leaves `expected_behavior` null. Review source
evidence and establish the expected behavior before creating a regression test.
A user flag or comment is not financial ground truth and is never automatically
turned into an expected answer or training data. Curated guard cases can use the
private regression format above; model-answer cases belong in the existing
explicit evaluation workflow.

Before deployment, validate the target query against an isolated PostgreSQL
instance with representative indexed fund metadata, broaden held-out source
formats, choose persistent shared feedback storage
for a multi-instance deployment. This local SQLite adapter is a development review
path, not a shared production queue. No production migration or deployment was
performed.
