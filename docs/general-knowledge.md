# Shared foundational knowledge

## Ownership and canonical sources

The six allowlisted UTF-8 Markdown files in `app/knowledge/` are the canonical
foundational knowledge collection. API maintainers own the loader and evidence
boundaries; content changes require review by someone familiar with the relevant
Silver Fund page or reporting implementation. `sf-chatbot/knowledge/README.md`
is maintainer documentation only. Do not maintain duplicate content there,
ingest these sources as private research, or add them to the vector index.

The filename is a stable document ID. Each response includes the selected section
heading and a SHA-256 version of the complete collection. Source review for this
initial collection used public About, History, Team, Tools, Performance, and
Alpha/Beta Guide pages, local frontend/API implementation, NYSE calendars, the
SEC financial-statement guide/Investor.gov, and CFA Institute valuation material.
Each content section identifies whether it describes verified organization or
implementation facts, general financial concepts, or information requiring live
data. The original source review could not resolve the development hostname;
no deployed development data or full private-research consistency audit is claimed.

## Selection and request flow

`app/services/chatbot_knowledge.py` reads the six explicit filenames once per
worker, validates missing files/symlinks/size, and caches their text. README and
other files are never loaded. No embeddings, database storage, external reads,
or selector model calls are involved.

Every answer-model invocation receives the overview's first section. Simple
keyword rules select relevant documents for calendar, data dates, fund tracks,
research, metrics, or website questions. A small lexical score orders complete
Markdown sections; up to four additional sections fit the 9,000-character
selection budget. Unknown topics receive overview sections drawn from market,
fund, and dashboard material. This is a bounded local selector, not a new vector
retrieval service. The existing deterministic tracking-error answer is retained.

Conservative educational classification routes standalone general questions and
short explanatory follow-ups around private research retrieval. That lane exposes
no portfolio tools. Mixed questions, actual fund metrics, named-company research,
manual/policy questions, holdings, and investment recommendations keep existing
financial/research routing and guards. Ambiguous financial cross-fund requests
still require clarification. Public descriptions of the educational tracks are
available under every selection.

Unknown or unsupported wording can fall through to the existing research/tool
runtime, which also receives foundational reference context when it reaches the
answer model. A selector miss does not authorize financial invention. Content
availability is deterministic; answer quality still needs model evaluation.

## Evidence and citations

Foundational references enter a separate reference-data block in the user message,
with `[K1]` through `[K5]` identifiers. They are never inserted into the research
`sources` passed to target/thesis/ownership evidence guards. Existing research
citations, SQL fund filters, tool fund enforcement, and financial abstentions remain.

The `sources` SSE event retains research `sources` and `answerContexts`. When
knowledge was supplied to inference it also carries `knowledgeSources` (document,
heading, excerpt, collection hash, kind) and exact `knowledgeContexts`. The updated
`sf-chatbot` evaluator combines both context arrays for answer evaluation but
retains research contexts and knowledge metadata separately. Old clients ignore
the new fields. The updated frontend shows K references as source excerpts without
private-document download buttons or fabricated PDF page numbers. Public source
links inside the excerpts remain normal safe-rendered Markdown links.

General knowledge cannot establish actual holdings, performance, market prices,
targets, recommendations, approval policies, live exchange status, or the actual
cause of an account-data delay. Those claims require their applicable database,
research, calendar or operational evidence. No calendar feed was added: an
ambiguous month/day must not acquire an invented year, weekday, or holiday.

## Structured follow-up context

The existing maximum of six same-fund context records is retained. Optional fields
are topic, allowlisted metric, ISO as-of/start/end dates, fund, subjects, and the
existing holdings intent. Request models reject unknown prose fields and invalid
dates/metrics. The frontend validates SSE hints, stores them with the completed
exchange, and sends only bounded same-selection records; retries retain the
original request context. No previous answer text is sent as context.

Successful tool results and deterministic holdings queries can supply date/period
metadata. No monetary values or targets are copied. The final `done` event carries
an optional `followup` object. Short date/meaning/calculation explanations reuse
reference hints; the prompt labels them unverified and not financial evidence.
A request for a new actual figure re-enters the database/research pipeline.
Other-fund financial follow-ups ask for clarification or a selection change.

Request-local capture runs inside its own Python Context because Starlette can
resume successive synchronous streaming iterations in different worker contexts.
Closing/cancelling the iterator closes the underlying traced stream and resets
capture. Existing tracing and opt-in privacy behavior remain in effect.

## Size and cost planning

Representative selected Markdown blocks, including section labels:

| Question | Characters | Estimated tokens (characters / 4) |
| --- | ---: | ---: |
| What is Silver Fund? | 3,767 | 942 |
| What are trading days? | 4,498 | 1,125 |
| Why that date? (date explanation context) | 4,543 | 1,136 |
| What is dividend yield? | 6,066 | 1,517 |
| What is valuation? | 4,444 | 1,111 |
| How does the dashboard work? | 4,765 | 1,192 |
| Unknown topic fallback | 4,096 | 1,024 |

These are offline character-based estimates, not a Bedrock tokenizer measurement.
The additional evidence-policy block adds roughly 300 tokens; structured hints
add a small variable amount. Plan on approximately 1,250–1,950 additional input
tokens per representative model call. Existing system text, research excerpts,
tool definitions/results and output are separate. The selected reference budget
is 9,000 characters; file and collection growth limits are 16,000 and 40,000.

At the repository's pinned planning rate of $0.33 per million Nova input tokens,
1,250–1,950 additional tokens is about $0.00041–$0.00064 per model call, or
$4.13–$6.44 per 10,000 calls. Financial tool loops resend context and can multiply
this cost; deterministic answers add no model cost. Prices and configured models
must be verified before budgeting. No prompt-cache savings are assumed, and no
paid model or embedding evaluation was authorized or performed for this change.

## Maintenance and validation

- Keep stable filenames and meaningful `##` headings; complete sections are the
  selection unit. Keep citations beside claims and use public web/repository URLs.
- State the relevant endpoint/view for implementation facts. Total portfolio,
  active portfolio and aggregate views do not necessarily share formulas.
- Change rules only for a demonstrated question gap; add offline classification,
  scope and evidence-boundary tests. Do not broaden generic handling to actual
  company/fund measurements or bypass a financial guard.
- Do not add current holdings, returns, price targets, credentials, private wiki
  content, refresh guarantees, or unverified investment mandates. Review source
  links when behavior changes; content edits are versioned by Git and response hash.
- Run `ruff check app tests scripts` and `pytest --no-cov` in the API checkout.
  For consumer parity, set `SF_EVALUATION_ADAPTER` to the sibling evaluator file.
  The deployment packaging test verifies exact allowlisted Markdown bytes and
  exclusion of README/private artifacts without deploying or uploading.
- In the frontend run `npm test`, `npx tsc --noEmit`, and lint changed files.
  In `sf-chatbot`, run `python -m unittest discover -s tests` and Ruff checks.

Offline validation passed 771 API tests (15 optional tests skipped), 261 frontend
tests, and 268 ingestion/evaluation tests run (30 skipped). Tests cover general
questions under every fund selection, short follow-ups, scope changes, forged
metadata, actual target abstention, successful tool metadata, request isolation,
model-disabled local mode, exact evaluation contexts, packaging and existing
financial/research regressions. A separately authorized authenticated live model
review remains necessary to assess generated prose quality and actual usage.

## Merge order and deployment effects

1. Merge the API PR into `dev` first. It accepts old requests, packages the
   Markdown, adds optional SSE fields, and enables general knowledge. The API's
   existing `dev` push workflow deploys to development when merged.
2. Merge the frontend PR into `dev` after the API is available. New metadata would
   be rejected by an older API request schema. The existing Amplify branch
   configuration deploys frontend changes when merged.
3. Merge the ingestion/evaluation PR into `main` independently; preferably before
   live evaluation so judges receive knowledge contexts. It accepts both old and
   new SSE streams. Its maintainer README points to the API's canonical sources.

Feature-branch pushes and draft PR creation do not authorize merge, deployment,
paid model calls, ingestion, or publication. No infrastructure, schema, AWS/S3,
prompt-cache, or embedding configuration is introduced. Production promotion
remains separate. Roll back the frontend before the API if new clients have
started sending the extended context fields.


## Existing PostgreSQL session index (December 23 follow-up)

The calendar fix now reads existing `public.calendar(date)` for recorded session-date membership, bounds and coverage. It uses the existing engine and read-only transactions; no new calendar service/library or pipeline is added. See [the current evidence and limitations](chatbot-conversation.md#read-only-inspection--december-23-2026). The date-only index has no close-time, exchange or refresh metadata: missing rows cannot prove holidays or processing delays, and current time alone cannot establish a completed session. The earlier no-feed implementation description refers to the original Markdown-only baseline; the table lookup now supplements it while preserving source boundaries and short-answer policy.
