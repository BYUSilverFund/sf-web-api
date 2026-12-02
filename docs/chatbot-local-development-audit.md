# Local chatbot verification — November 23, 2026

The existing conversation implementation passes the exact two-turn request:
“What is the main idea why we bought Celsius?” followed by “What was our target
price for that?” in Grad. The UI stores SSE subjects on completed messages and
sends up to six same-fund subject lists through liveAdapter to ChatRequest.context.
The API resolves the subject before retrieval. Prior answer text is never evidence.
Explicit APH overrides CELH; changing to Quant requires clarification for an
unqualified follow-up. No company-specific follow-up was hardcoded.

This pass improves target deduplication across unknown/document-author attribution
while retaining both labels, every citation, supplied author, date and horizon.
Conflicting targets remain visible. Scenario detection recognizes method estimates
and suffix scenario labels without relabeling an earlier target from a later sentence.
Purchase-rationale quotations reject actors that disagree with source fund metadata.
Workbook discovery retains worksheets and citations from duplicate file references
and displays the original indexed document key. It invents no external URL.

The four previous private questions remain saved in
`.local-chatbot/research-cases.json` with reviewed source snapshots and expectations:

1. What is our target price for CELH?
2. What target prices appear in APH research?
3. What is our target price for $NOTINCATALOG?
4. Which document contains the investment thesis for APH?

They pass through both the guarded answer service and API/SSE route. The fourth
case deliberately uses the saved missing-evidence snapshot; it does not assert
that the current full APH index has no thesis. New local-index route checks cover
the exact conversation, Grad/Quant isolation, missing targets and APH discovery.
They block Bedrock, remote embeddings, portfolio tools and database connections.

## Results

- API: 413 passed, five database integration skips; repository Ruff passed.
- Frontend: 220 passed; TypeScript, assistant ESLint/Prettier and build passed.
  Repository ESLint exited successfully with 36 formatting warnings in existing
  ignored browser verification scripts.
- Unchanged ingestion checkout: 148 tests run, four integration skips; Ruff passed.
- Browser feedback: compact and expanded layouts passed, eight current submissions
  (including four flags and two negative ratings), nine network attempts due to one
  simulated 503/retry, zero browser errors. All eight snapshots exactly matched
  the existing local SQLite store's read-only review export. Historical rows were
  retained. The standard `.feedback/feedback.sqlite3` also exported successfully.

Private evidence is in `.local-chatbot/development-audit-results.json`,
`development-audit-tests.log`, `development-audit-browser-review.json` and
`development-audit-feedback-verification.json`. Browser evidence remains under
`sf-web-app/.local-feedback-browser/`.

Reproduce from sf-web-api:

```bash
CHATBOT_RESEARCH_CASES_PATH=.local-chatbot/research-cases.json \
CHATBOT_AUDIT_RECORDS=/absolute/path/to/sf-chatbot/.retrieval-runs/grad-research-20261120/final \
.venv/bin/pytest -q
.venv/bin/ruff check .
```

## Integration readiness

Ready for an AWS **development integration audit**, with live model calls separately
opted in and budgeted. This is not AWS integration sign-off: isolated PostgreSQL
integration remains unexecuted, AWS original-document delivery is not implemented
by the local download route, and multi-instance feedback needs persistent shared
storage. Live Bedrock output was not evaluated in this pass. The local index is a
small CELH/APH corpus, and arbitrary names or language may require clarification.
Auth in browser verification used an isolated local test dependency; production
Cognito was not integration-tested. Existing production auth code was unchanged.

No ingestion code, original research, production database, S3, Airflow or SharePoint
was changed. No deployments, commits or PRs were created.

## Holdings conversation follow-up

The reported `what do we hold` → `all of them` exchange now lists the selected
fund's latest dated holdings through deterministic database reads. SSE metadata
carries a bounded `holdings` intent; the frontend retains and sends it in
same-fund context. Fund changes cannot inherit this intent. Unknown broad
follow-ups ask for clarification rather than going to a research model.

The holdings table distinguishes long/short positions, omits zero shares and
labels missing quantities. Database errors cannot become empty-position claims.
A read-only smoke check against the configured Grad database returned 17 table
entries; its output is private in `.local-chatbot/grad-holdings-list-smoke.txt`.
Frontend verification: 222 tests passed, TypeScript, assistant ESLint and Prettier
passed. Regression coverage includes exact wording, intent transport, fund
isolation and empty/zero/missing-quantity snapshots. Live models are not needed
for these holdings answers.

### Highest-value holdings

`Which Grad holdings have the highest value?` now uses deterministic portfolio
retrieval in local research mode. It ranks up to ten positions by signed recorded
value on the fund's latest `holding_returns` snapshot, matching the holdings-list
snapshot source. Missing/invalid quantities or values are disclosed and never
invented; zero positions are omitted. Fund conflicts stop before querying, and
research, dividend, return and cross-fund-total questions retain separate routes.
The exact question passed a read-only Grad database smoke check (ten ranked rows;
private `.local-chatbot/grad-holdings-ranking-smoke.txt`). No live model call was
needed. API regression suite: 431 passed, five integration skips; Ruff passed.
