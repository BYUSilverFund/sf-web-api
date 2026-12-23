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

The runtime now queries the existing `public.calendar` table through the existing SQLAlchemy engine, inside a read-only transaction. No calendar service, new library, schema, job or AWS configuration is introduced. Explicit date/session and close-time questions use the general lane without private research retrieval; company-specific and mixed financial requests retain their guards.

### Read-only inspection — December 23, 2026

- Schema: one non-null `date DATE` column, protected by `calendar_pkey` (unique B-tree primary key).
- Coverage at approximately 21:56–21:59 UTC: **1,753 rows, January 2, 2020 through December 22, 2026**. December 22 is present; December 23 is not. No future rows were found. Nearby recorded dates are December 18, 21 and 22; December 19 is absent.
- The inspected years contain 253, 252, 251, 250, 252, 250 and 245 records respectively for 2020–2026. This is an observed date index, not a forward-looking complete exchange schedule.
- No exchange identifier, market-open/close timestamp, early-close data, source version or refresh timestamp is stored. Recent coverage demonstrates data through December 22, not proof that its maintenance job is currently healthy or that a December 23 row is overdue. PostgreSQL statistics/autoanalyze do not establish last pipeline refresh. No pipeline code or configuration was inspected or changed.
- No existing API reads, database views or SQL-function references to this table were found in the inspected API/database definitions. Its external pipeline usage remains outside this change's scope.

### Evidence boundaries

For date/freshness explanations, the server supplies its current UTC instant and derives the current New York calendar date using standard-library timezone handling. It separately reads calendar bounds, date membership, latest recorded date on/before that local date, and recorded rows after a portfolio date **only if that date was independently rechecked**. Browser hints can request membership checks but never establish the portfolio as-of date.

A scoped portfolio-value follow-up continues to reuse the existing latest-value lookup, supplying only its actual record date/status to the model, not the amount. Every current/requested date is distinguished from actual portfolio data. A missing calendar row means **not recorded**, including inside coverage; it must not be labeled a verified holiday, exchange closure or processing failure. Counts after a portfolio date are counts of recorded dates, not proof of overdue updates or completed sessions. Empty/failed/stale coverage is explicitly surfaced; no weekday-based holiday fallback is permitted. Local research mode does not access the shared calendar.

The table cannot establish an actual market-close time, whether today's session has finished, or a processing delay's cause. Do not turn a date-only row into a 4 p.m. close assumption, especially for early closes or an unspecified exchange. Server time is an instant, not a verified exchange schedule. Any future need for exact close timestamps requires separately reviewed authoritative schedule data; this change deliberately retains uncertainty instead of adding another calendar system.

Complete ISO and English month/day/year dates still get Python-computed weekdays, independently of session membership. December 22, 2026 is Tuesday; December 19 is Saturday. Ambiguous dates such as “Dec 11” get no inferred year. Calendar arithmetic never establishes market-session status.

Expected short response shape with the inspected snapshot: “The calendar records December 22, but has no December 23 entry yet. That does not establish a holiday, a completed session, or why portfolio processing has not produced a later record.” This is an illustrative response, not a live generated answer. Routine answers retain the existing 1–3 sentence policy; explicitly detailed questions may be longer.

## Verification

Run the full API suite, Ruff lint/format, and the conversation/current-value/knowledge/evidence regressions. Tests use mocked models, database lookups, and telemetry. They verify routing, source boundaries, current-request date evidence, date computation and prompt policy; they cannot establish live generated prose quality. No paid Bedrock calls, AWS changes, database writes, research changes or feedback changes are part of this work.

After review and an API-first development deployment, verify actual all-fund records/dates, short and detailed follow-ups, concept definitions and specific-company abstentions with an explicitly approved model budget. Frontend scrolling/rendering changes are a separate PR and are compatible with the existing SSE contract.

### Direct answers for today's date and session status

A live answer after the table integration still incorrectly concluded “today is not a trading day” from an absent row, despite its preceding caveat. Prompt instructions alone did not prevent that contradiction or the multi-section response. Exact routine date/today-session questions now bypass model generation and return one or two sentences directly from server-clock and calendar data.

- “What's today's date?” uses the server instant and explicitly labeled New York date; it needs neither a model nor the database.
- “Is today a trading day?” answers **yes** when today's row exists. It does not claim the session is currently open or finished.
- If coverage ends yesterday, the response says the table cannot determine today's status. If a row is absent even within coverage, it distinguishes a non-trading day from missing data instead of asserting either. Empty/unavailable calendars remain unknown.
- Generated responses also receive current server-clock metadata, independent of a calendar lookup. Mixed company/financial questions do not enter the exact routine route.

Example for the inspected December 23 snapshot: “Today is **Wednesday, December 23, 2026** (New York time). The database calendar only records dates through **2026-12-22**, so I cannot determine today's trading-day status from it.” This is intentionally not a fabricated yes/no: the date-only table provides no explicit negative session status or completeness/refresh guarantee.

### Natural combined calendar questions

The follow-up live question “what is today is it a trading day” exposed an exact-string gap: it was not recognized by the routine handler, so the generic pronoun resolver requested a company ticker. The handler now uses a complete-input grammar for date and trading-session clauses, either alone or combined in either order. It normalizes contractions, punctuation, whitespace, a trading-day hyphen, and polite prefixes/suffixes; conjunctions between the clauses are optional.

Regression coverage includes the exact live phrase, punctuation-free and punctuated combinations, reversed clauses, date-only variants, all four primary fund selections, stale versus present calendar data, and prior company context. These requests bypass company clarification, private research, embeddings and model generation. Requests with additional company/portfolio instructions must fail the complete-input match and keep their existing financial routing. The response/date-evidence rules are unchanged: present session row gives yes; missing coverage stays unknown rather than an invented no.


### Published schedule fallback for incomplete observation coverage

The next live finding showed the limit of an observation-only answer: on December 23, the database stopped at December 22, but the user was asking about the scheduled session rather than whether a row had arrived. The table is inadequate for that forward/current-date question by itself. The API now also uses reviewed NYSE holiday and early-close exceptions for 2026–2028 in the existing financial module, sourced from the [official schedule](https://www.nyse.com/trade/hours-calendars) and [NYSE/ICE release](https://ir.theice.com/press/news-details/2025/NYSE-Group-Announces-2026-2027-and-2028-Holiday-and-Early-Closings-Calendar/default.aspx). No new service, dependency, database table, pipeline or runtime web request is introduced.

An observed session remains database evidence. When a date is not recorded, the independently reviewed schedule can establish whether it is a **scheduled NYSE US equity trading day**, including an early-close day. It does not establish that a session is currently open/closed, an unscheduled closure did not occur, another exchange follows that calendar, or portfolio data is fresh. A recorded date conflicting with a published holiday/weekend produces an explicit source disagreement. No schedule fallback exists outside the reviewed years, or in local research mode.

Expected response for the inspected snapshot: “Yes—today, Wednesday, December 23, 2026, is a scheduled NYSE US equity trading day ([NYSE calendar](https://www.nyse.com/trade/hours-calendars)). The database calendar ends on December 22; that is separate from whether today's portfolio data has arrived.” December 24 remains a trading day with an early close, while December 25 is a published holiday. Schedule data/observance tests are offline; generated prose still needs approved live acceptance.

Future maintenance must re-review the authoritative exceptions/year bounds and any published changes, not infer future observed dates. Calendar observations are read-only and never backfilled by chatbot requests. The earlier unknown-only behavior describes the table-only baseline and is superseded within reviewed schedule coverage.

Read-only cross-check: all **245** stored 2026 calendar dates through December 22 exactly matched the published NYSE schedule over the same January 1–December 22 boundary: zero extra recorded dates and zero scheduled dates missing within that historical interval. This supports the fallback's compatibility with the observed table; it does not turn December 23's absent row into proof of processing failure or independently verify a future live session.
