# Current fund value routing

Questions asking for one fund's current/latest total value use a deterministic
portfolio-database lookup before research retrieval, embeddings, or model calls.
Common transpositions in `current` and `value` are recognized only within this
intent. The selected fund is preserved; conflicting fund names require
clarification, and an unspecified fund is never guessed.
Common contracted questions (`What's our fund worth?`), explicit reviewed fund
names (`What is Grad worth?`), and fund/account balance wording use the same
verified lookup. Educational track value, mandate, and strategy questions remain
outside this financial route.

The bounded SELECT reads the latest finite `fund_returns.value` for that account,
excludes future dates, and rejects duplicate rows for the latest date. The answer
states the actual as-of date and stored reporting units. Records over seven days
old are explicitly stale; no real-time valuation or verified currency is implied.
Missing, invalid or unavailable data produces an abstention without model fallback.
Local research mode cannot access portfolio data. Document definitions, historical
questions, returns, individual positions and cross-fund comparisons keep their
existing routes.

Tracing records a request root and a parented `chatbot.tool` child with
`tool.name=get_latest_fund_value`, terminal research diagnostics, status and as-of
date. Amounts, database results, questions and answers are not added to hosted
span attributes. No model/retrieval children are expected for this direct path.
The output guard also rejects textual internal tool names and simulated-tool
protocol instead of presenting them as a financial answer.

No migration, new environment setting, paid call, feedback submission or shared
database write is required. A merge into `dev` triggers the existing API deployment.
Validate the deployed commit and health before checking the current-value question
in the authenticated development site.
