# Research decision tracing

When retrieval or evidence validation rejects an answer, execution spans alone do
not explain the decision. This branch adds metadata-only diagnostics to the
existing OpenTelemetry/Arize path, without changing answers, fund filters,
retrieval ranking, model configuration, collector configuration or deployment
triggers. No new observability platform or external export is introduced.

## Dependency and review

This branch stacks on `feat/research-accuracy` (commit `efe59f35b8d4e623aec5e2cb74477fc6f8d78b82`).
It instruments that implementation's native retrieval, new intent helper and
financial evidence rules, including `thesis_sources`. Review the tracing-only
diff against the accuracy branch. The eventual integration target is `dev`:
merge accuracy first, then retarget/rebase this branch as needed, especially if
accuracy is squash-merged. Neither branch should be merged until development
deployment timing is approved: the existing `dev` push workflow deploys the API.

## Closed telemetry schema

`app/research_diagnostics.py` accepts only these decision attributes:

- Enumerated strategy, ranking method, intent, evidence rejection reason,
  final outcome and deterministic/model path.
- Bounded integer candidate/selected/rejected/helper/duplicate/company counts and
  candidate/section limits; booleans for active filters and candidate truncation.
- Finite similarity minima/maxima clamped to [-1, 1]; these are retrieval scores,
  never financial values or probabilities.

Every key and string value is allowlisted. Unknown fields, free-form strings,
invalid enum values, boolean counts, non-finite scores and unbounded counts are
ignored. Questions, answers, research text, source paths/names, company names,
financial figures, credentials and user identities are not accepted. Existing
hosted content-capture restrictions and exception sanitization remain in place.

Strategy/count/score attributes live on retrieval spans; final outcomes live on
the request span. Reasons include invalid references, empty excerpts, company
mismatches, absent literal targets, formula/unverified cells, absent explicit
theses and absent sources. Counts describe the bounded candidate set, not the
entire library. A single reason attribute reflects the last recorded reason on
that span; it is not a per-source rejection ledger. `model_generated` records a
completed model path, not a correctness judgment.

## Validation and operational limits

Synthetic tests exercise the real request span with an in-memory exporter and
check that no research payload appears in hosted-destination attributes. Unit
checks reject private/free-form fields and invalid bounds. Existing hosted
telemetry, batching, feedback, cancellation and privacy suites remain applicable.
The runtime packager includes the new diagnostics module and excludes local
secrets, research caches, feedback stores and generated outputs.

Hosted Arize receipt must be verified after a separately authorized development
deployment; no live spans, feedback annotations or model calls are sent by these
tests. Feedback persistence/export configuration remains unchanged. A guard
abstention can be correct when coverage or reviewed attribution is missing.
