# Running the local research chatbot

The existing website chatbot at **http://localhost:3000** now supports a
strictly development-only source mode. The current development API is configured
to use the 16 prepared CELH/APH research records. Sign in normally, start a new
chat, select **Grad**, and ask a research question. Answers show **Local research**
in their message label; citations and feedback use the normal interface.

Examples:

- What are the main thesis points for CELH?
- What is our target price for CELH?
- Find the valuation model for APH.
- Which document contains the investment thesis for APH?

The server's `/health` response identifies `chatbot.dataSource: local_research`,
`documents: 16`, and `fund: grad`. All Funds also includes the Grad records; other
funds do not get Grad research. Follow-ups retain bounded company context within the selected fund.

## Configuration

Development-only API `.env` settings:

```dotenv
APP_ENVIRONMENT=development
CHATBOT_LOCAL_RESEARCH_DIR=/absolute/path/to/sf-chatbot/.retrieval-runs/grad-research-20261120/final
CHATBOT_LOCAL_RESEARCH_ALLOW_BEDROCK=false
AWS_PROFILE=serverless
AWS_REGION=us-west-2
```

The local development configuration has been enabled in this workspace. Restart
or let the existing `uvicorn app.main:app --reload` process reload after changing
these settings. The frontend continues using its existing `http://localhost:8000`
API base and Cognito sign-in. No authentication bypass or extra public test server
is required. The API rejects local-source configuration outside local/development
mode, and will not fall back to RDS if local retrieval fails.

For source review without live generated answers, set
`CHATBOT_LOCAL_RESEARCH_ALLOW_BEDROCK=false`. Deterministic source-backed target
answers and citations still work. Thesis and workbook-discovery answers now use deterministic, cited source excerpts. Other research questions use the existing Bedrock configuration when enabled. Live questions may incur model costs;
no new document summarization, remote query embedding, S3 uploads or indexing are
performed by this workflow.

To restore normal database-backed chat retrieval, remove or empty
`CHATBOT_LOCAL_RESEARCH_DIR` and restart the API. The production/default path is
otherwise unchanged. No production configuration or database was modified.

## Source/runtime boundary

`sf-chatbot/scripts/query_local_research.py` is a JSON stdin/stdout bridge to the
existing `retrieve_evidence` and active-record loader. It does not generate answers.
Its separate Python process avoids collisions between the projects' `app` package
names. It verifies artifact paths, explicit Grad ownership and original file hashes
before querying; stale or modified source records fail instead of silently being
used. Intent budgets are three thesis references, five general/discovery references, and up to 32 direct target-price references, subject to the API context budget. Workbook discovery deduplicates files before applying its limit; target questions retain distinct evidence instead of workbook formulas.

`sf-web-api/app/services/local_research.py` invokes that maintained retriever using
sf-chatbot's existing virtual environment. The normal API streaming/answer code,
target safeguards, citations, Cognito authentication, feedback and frontend are
reused. The source directory is server configuration, never a browser parameter.
Only the active manifest's record files are loaded, excluding historical cache
variants. There is no second chatbot runtime.

Document database retrieval and query embeddings are skipped in this mode. Model-selected portfolio tool execution remains blocked, and Bedrock calls have no portfolio tool config. Explicit holding-existence questions now use a separate deterministic read-only query against the configured portfolio database; they never retrieve research or call a model.
Cost basis, trades and dividend data are outside the research path;
research documents must not be interpreted as that portfolio database. Normal
non-chat portfolio API routes are unchanged.

This remains the small development corpus and lexical section retriever described
in the ingestion report. Hidden provider templates, oversized excerpts, OCR errors
and image-only content remain limitations. Workbook formulas are not verified
results. Inspect citations and flag bad answers using the existing feedback controls.

## Verification

- Full API suite including private reviewed research cases: 388 passed, five PostgreSQL integration checks skipped.
- Ingestion suite: 148 tests run, four database integration skips, zero failures.
- Full frontend suite: 220 passed; TypeScript, assistant ESLint and formatting passed.
- Actual local records passed CELH target conflict, APH thesis and APH model-discovery
  tests through the API/SSE route with database connections and remote query
  embeddings blocked. Earlier baseline checks used Bedrock; current thesis/discovery
  checks use deterministic cited source excerpts with model calls blocked.
- Quant filtering returned no CELH results, as required. Returned answer/source
  snapshots also pass the feedback API's size/shape checks.

Private evidence/results: `.local-chatbot/local-research-live-results.json`,
`.local-chatbot/local-research-route-results.json`, and
`.local-chatbot/local-research-tests.log`. Original research, generated answers and
local configuration remain ignored by Git. No RDS writes, original-file edits,
S3 uploads, deployments, Airflow/SharePoint changes, commits, pushes or PRs.

## Conversation and workbook regression checks

The UI sends at most six recent same-fund subject lists. It never sends previous
financial answer text as evidence. Explicit company changes override context;
ambiguous follow-ups request clarification. New chat clears context. Start a new
chat after updating from older messages that lack subject metadata.

Target rows group equivalent values only when company, currency, attribution and
horizon agree. Every supporting citation/date remains attached. Thesis answers
use short cited source points and distinguish investment ideas from actual fund
purchase decisions. A purchase reason requires an explicit fund/company decision
statement; a Buy recommendation alone does not establish one.

Model discovery offers original workbooks through authenticated
`GET /chat/documents/{document_id}?fund=grad`. In local research mode it verifies the active manifest,
selected fund and original SHA-256 before returning XLSX/XLSM bytes. Outside local
mode, the same authenticated route resolves one trusted indexed database document,
validates its source identity and fund metadata, and streams the pinned private S3
revision. It supports PDF, PPTX, DOCX, XLSX and XLSM. Cognito access remains the
existing application model: every authenticated user can access known funds;
the selected fund narrows results. No groups, signed URL ticket or S3 CORS change
is required. This implementation still needs development deployment and a live
authenticated smoke test.

Verified in compact and expanded layouts using actual CELH/APH local research:
contextual target follow-ups, explicit APH topic changes, three distinct workbooks,
byte-identical XLSX/XLSM downloads, short cited theses and fund-change clarification.
Flag review exports retain both original and resolved questions and subject context.
Private evidence: frontend `.local-feedback-browser/conversation-results.json` and
API `.local-chatbot/conversation-review.jsonl` (a JSON array despite its filename).

### Holdings checks alongside local documents

`do we hold celsisu` and `look at the databse do we hild celsisu` resolve to
CELH and query the selected fund's latest `holding_returns` snapshot. The response
states its as-of date and signed share quantity, distinguishes absent, zero and
missing quantities, and reports connection failures without claiming no holding.
No date range is invented. All Funds requests require a selected fund. No writes
or document-to-holdings inference occur. Metadata labels this `portfolio_database`.
The reviewed Celsius misspellings also normalize thesis retrieval to CELH, avoiding
unrelated APH evidence.

Combined questions such as "Do we hold Celsius and why did we buy it" now run
both paths: a dated database holding check first, followed by cited research.
Metadata labels these `portfolio_database_and_research`. A successful position
lookup establishes the recorded position, not the reason for its purchase. A
failed lookup cannot become a negative holding claim; the research answer can
still explain the thesis separately. Regression checks cover both positive and
absent positions and database failure.
