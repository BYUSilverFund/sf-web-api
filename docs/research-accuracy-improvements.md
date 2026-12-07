# Research retrieval and evidence accuracy — December 7, 2026

This branch contains research retrieval, attribution, evidence and context changes.
The companion `feat/arize-decision-tracing` branch adds decision observability on
top of this implementation. Neither branch changes deployment triggers. No paid
model call, embedding generation, AWS write, migration or S3 change is required.

## Findings, in impact order

1. Coverage dominates live accuracy. A fresh paginated S3 inventory found 2,051
   non-folder objects under `originals/`: 2,025 supported PDF/Word/PowerPoint/Excel
   files, of which only 13 are indexed; 26 other files require separate review.
   The PostgreSQL baseline remains Grad 5/69, Undergrad 7/135, Quant 1/109
   documents/chunks. Missing indexed evidence cannot be fixed by ranking or a model.
2. The selector allowed hidden worksheet data and repeated passages to crowd out
   direct evidence. The SQL section cap could also remove direct intent matches
   before reranking. Native candidates now order explicit thesis/target matches
   before vector distance, within the same strict fund/company predicates and
   bounded limits. Selection prefers visible evidence, explicit intent matches,
   distinct documents within an evidence tier, and non-repeated passages.
3. Every worksheet target was rejected. The runtime now preserves ingestion's
   literal/formula distinction and accepts a complete target-price assertion only
   when it is literal text in a specifically cited cell of the cited worksheet.
   Adjacent numeric cells, formula expressions and cached formula values remain
   ineligible. No formula is calculated or financial arithmetic inferred.
4. All 13 indexed documents lack reviewed internal/external authority metadata.
   A document author's "our" is not Silver Fund ownership. Reviewed external
   estimates are labeled third-party; internal author estimates require explicit
   reviewed authority. Own-thesis requests require reviewed internal evidence.
   Missing classifications remain unknown. Dates are never inferred from S3 time.
5. Sector-report primary subjects cannot all own every target: multi-company
   passages now require a unique company named on the target line. Base/bull/bear
   scenario labels remain distinct, so different scenarios are not automatically
   labeled conflicting revisions. Historical targets remain historical. Conflicting
   same-role/horizon/scenario values remain visible; no latest target is guessed.
6. Retrieval recognizes reviewed source names, but the legacy evidence filter
   could reinterpret the last word of a new company's name as a different ticker.
   Evidence filtering now resolves aliases from reviewed primary-subject metadata.
   A correction SSE meta event supplies matched subjects for same-fund follow-ups.
   The initial context resolver still has a small legacy alias list: an unresolved
   purchase question may ask for a ticker before discovery. This remains a safe
   limitation, not a reason to infer an entity from unrelated excerpts.

## Evaluation and limits

`python -m scripts.research_accuracy` runs 32 controlled selector cases spanning
four synthetic companies, four fund contexts, four reference formats, and thesis,
target, metric and workbook intents. Fund labels are fixture contexts: this
benchmark does not itself establish SQL isolation. Nine negative financial controls
reject formulas, formula-looking text and unsupported standalone numbers.

| Controlled metric | Original code | Local changes |
| --- | ---: | ---: |
| Relevant document recall@5, 32 cases | 16/32 | 32/32 |
| Citation identity preservation | 32/32 | 32/32 |
| Supported complete literal-cell assertions | 0/6 | 6/6 |
| False abstention, those six cases | 100% | 0% |
| Unsupported claims, nine negative controls | 0/9 | 0/9 |

Representative selector median latency was approximately 0.11 ms before and
0.13 ms after on this machine, including candidate copying. These are controlled
regression measurements, not a production accuracy estimate or statistical latency
benchmark. No universal vector threshold was introduced without calibration.

The ingestion repository's saved-vector replay preserves 6/6 expected-document
hits and 8/8 fund-isolation and citation-integrity checks before/after. The cases
cover Corpay, Kinsale, Gap, UnitedHealth, an IT sector report, an Uber workbook,
and two negative controls. Replay median retrieval was roughly 4.9 ms before and
5.6 ms after. No new vectors or model output were produced.

SELECT-only shadow checks of the changed API against AWS confirmed fund isolation
for Grad, Undergrad, Quant, All Funds, Brigham Capital and Quant Paper. Using the
existing saved CELH query vector selected five visible chunks (previous saved
reproduction included two hidden helper chunks), but correctly still abstained:
only ANR is indexed, and no eligible internal target is supplied. Database counts
were unchanged. This verifies SQL execution, not deployed behavior.

Existing API, hosted tracing/privacy, citation, context/fund-switching, portfolio
tool and frontend tests remain the broader regression coverage. Live generated
answer accuracy, recommendations and end-to-end model citation correctness have
not been measured: paid model calls remain unauthorized. The private local audit
must not be run without intercepting its historical report write.

Pre-split combined validation: API **531 passed, 15 skipped**; ingestion **249 run, 17 skipped**
(232 passed); frontend **240 passed**. Nine additional private local cases passed
with the audit report write intercepted and its original file hash unchanged.
Both repositories passed Ruff lint/format checks and selector parity. Optional
isolated PostgreSQL tests remain skipped; the changed SQL was separately exercised
through SELECT-only AWS shadow queries, not through integration tests that write.

## Branch dependencies and operational boundaries

`feat/research-accuracy` is based directly on API `dev` and runs without the new
Arize diagnostic module. `feat/arize-decision-tracing` stacks on this branch: its
candidate and outcome instrumentation uses the new intent and evidence helpers.
Review accuracy first, then the tracing-only difference; the eventual integration
target for both is `dev`. Merging to `dev` triggers the existing development
deployment workflow, so merge timing requires deployment review.

The ingestion companion `feat/research-coverage-audit` targets `main` and includes
the byte-identical selector used for saved-vector replay. Its existing parity test
runs when a sibling API checkout is present. The repositories have no new runtime
package dependency on each other. Existing frontend citation and SSE metadata
support is reused without frontend code changes.

Remaining work: review and publish bounded source cohorts; calibrate retrieval on
larger held-out cached questions before changing budgets or similarity thresholds;
review richer cross-cell financial semantics; verify signed-in browser behavior
and hosted trace receipt after an authorized development deployment. Feedback
durability/export configuration from the prior assessment remains unchanged.
