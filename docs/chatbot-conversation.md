# Conversational routing and date explanations

## Latest values for every fund

The single-fund deterministic route previously intercepted “What is the current value of each fund?” and required one selection. The new listing intent uses the existing `latest_fund_value` service once per canonical fund. It reports each record's own date, stale/missing/failed status, and stored reporting units, without an aggregate or a ranking. Existing `compare_fund_values` deliberately retains its different contract: rankings on a recent common date. No duplicate SQL or change to that tool is needed.

With All Funds selected, a mocked example is:

| Fund | Latest recorded value | As of | Status |
| --- | ---: | --- | --- |
| Grad | 100.25 | 2026-12-21 | Latest recorded |
| Undergrad | 200.50 | 2026-12-01 | Stale (over seven days old) |
| Quant | Unverified | — | Lookup failed |

These are synthetic test values, not actual fund records. The response also enumerates other configured funds and states that currency is unspecified, dates may differ, and no combined total/ranking is implied. A selected single-fund scope rejects all-fund requests and never silently broadens access. Local research mode does not read portfolio data.

## Educational definitions and answer length

The educational classifier previously recognized a lone “price target” definition but not a comparison with market price. Exact concept-only comparisons now use the existing Markdown section, with knowledge citations, without a ticker or private retrieval. Company-specific quotes, targets, recommendations, mixed requests and document questions remain on their existing evidence-protected paths.

Before: “Which company do you mean? Please name its ticker.”

Expected generated answer: “A market price is an observed trading price. A price target is an estimate for a future horizon, not a guaranteed price [supporting knowledge citation].”

All generated answers receive a direct-answer-first policy: approximately 1–3 sentences for routine questions, without unnecessary headings or lists. Explicit explanation/analysis/detail/formula requests allow the needed depth. Caveats and citations take precedence over a sentence target. Context resolution's injected “Explain data dates and freshness” instruction does not count as a user request for detail. Plain tracking-error definitions are concise; requested formulas/calculation explanations keep the full reviewed mathematical response. Single-fund deterministic value wording retains its essential date/units/staleness caveats more briefly.

## Calendar and freshness

Explicit complete ISO and English month/day/year dates get Python-computed weekdays in the model's system context. December 22, 2026 is Tuesday; December 19 is Saturday. Ambiguous dates such as “Dec 11” get no inferred year or weekday. Computed weekdays do not establish exchange sessions, holidays, database freshness or processing status.

A scoped portfolio-value date follow-up reuses the latest-value lookup to supply only the actual record date/status, not the amount, to the model. Missing/failed reads prohibit confirming a latest date. Client-supplied historical hints remain unverified, and pipeline delays cannot be diagnosed from either a weekday or the portfolio table. Other metric/date explanations remain conditional unless their corresponding source was actually checked.

Expected short explanation: “The latest recorded value is dated [rechecked date]. Records can lag completed trading sessions, but that date alone does not tell us why a later record is absent.” This is a response-shape example, not a claim about a current record or observed model output.

## Verification

Run the full API suite, Ruff lint/format, and the conversation/current-value/knowledge/evidence regressions. Tests use mocked models, database lookups, and telemetry. They verify routing, source boundaries, current-request date evidence, date computation and prompt policy; they cannot establish live generated prose quality. No paid Bedrock calls, AWS changes, database writes, research changes or feedback changes are part of this work.

After review and an API-first development deployment, verify actual all-fund records/dates, short and detailed follow-ups, concept definitions and specific-company abstentions with an explicitly approved model budget. Frontend scrolling/rendering changes are a separate PR and are compatible with the existing SSE contract.
