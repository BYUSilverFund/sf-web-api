# Dashboard and data interpretation

<!-- Content owner: API maintainers; source review: 2026-12-14; scope: shared foundational reference. Review changes against the linked primary sources. -->

## Verified website behavior: scope and date range

The performance interface provides All Funds and individual reporting scopes, a fund-versus-benchmark chart, summary metrics, holdings navigation, and CSV downloads. Range controls include Cohort, week, month, multi-month, year, maximum history, and custom dates. A Cohort range is an application-defined reporting window; consult the selected dates rather than assuming a calendar year or a documented student tenure.

Sources: [Performance page](https://silverfund.byu.edu/performance); [performance interface source](https://github.com/BYUSilverFund/sf-web-app/blob/dev/src/app/performance/page.tsx); [date presets](https://github.com/BYUSilverFund/sf-web-app/blob/dev/src/lib/utils.ts); [chart](https://github.com/BYUSilverFund/sf-web-app/blob/dev/src/components/PerformanceChart.tsx). Repository observations describe this checkout, not a verified deployment version.

## Verified implementation: requested dates versus available observations

The portfolio API filters stored `fund_returns` rows to the requested interval. Summary start and end come from the minimum and maximum available row dates; value comes from the last row. Its `trading_days` count is the number of distinct stored dates, not an independent exchange-calendar completeness check. A requested end date does not guarantee a row exists on that date.

Source: [portfolio service: summary and time series](https://github.com/BYUSilverFund/sf-web-api/blob/dev/app/services/portfolio.py).

## Verified implementation: positions, holdings, and trades

The top-positions service selects the latest stored `report_date` for the selected account and ranks up to ten positions by quantity multiplied by mark price. Latest means latest stored for that account; it does not independently establish that the data are current today.

The All Holdings page includes holdings from the selected historical interval without an active-only filter. A historical table row or homepage company logo is insufficient evidence that a security is held now. Holdings summaries, position snapshots, trades, and dividend records are different views and may have different dates. A trade date describes execution; a position report date describes a snapshot.

Sources: [top positions service](https://github.com/BYUSilverFund/sf-web-api/blob/dev/app/services/top_positions.py); [All Holdings page](https://github.com/BYUSilverFund/sf-web-app/blob/dev/src/app/performance/[fund]/all-holdings/page.tsx); [holdings service](https://github.com/BYUSilverFund/sf-web-api/blob/dev/app/services/all_holdings.py); [homepage cards](https://github.com/BYUSilverFund/sf-web-app/blob/dev/src/components/HomeContent.tsx); [table tooltips](https://github.com/BYUSilverFund/sf-web-app/blob/dev/src/lib/tabletooltips.tsx).

## General explanation: why an earlier date may be displayed

A displayed date may describe the last completed trading session, the latest account report received, the last successfully processed observation, or the last observation inside a selected historical window. Weekends, exchange holidays, an unfinished session, provider timing, and processing delays are possible explanations. A page refresh does not create a newer source record.

Distinguish the **observation/report date**, **source publication time**, **processing time**, and **page-view time**. They need not match. A report date is not automatically a trade execution date, settlement date, or research publication date. Time-zone handling can also affect timestamp presentation; do not shift a date-only report field without evidence.

Sources: [market-calendar explanation](market-basics.md); [portfolio date selection](https://github.com/BYUSilverFund/sf-web-api/blob/dev/app/services/portfolio.py); [position report selection](https://github.com/BYUSilverFund/sf-web-api/blob/dev/app/services/top_positions.py). The possible operational causes above are general explanations, not verified Silver Fund refresh schedules.

## Live-data requirement: determine whether an observation is stale

For a specific date question, establish the fund, metric, year, selected range, displayed as-of date, relevant exchange, and current time zone. Compare the last completed applicable session with the latest available record. A record older than expected could indicate missing coverage or processing delay; a weekend alone cannot explain every gap. Confirm the source or processing status before asserting a cause, outage, or next update time.

This knowledge base contains no verified refresh deadline, current database state, or live exchange status. An earlier date can be appropriate without proving that all data are fresh.

## Verified definitions: reported value, return, and dividend yield

The website formats values as currency, sometimes abbreviated in millions, and returns as percentages. Formatting does not independently verify stored currency units. The API documentation defines reported portfolio value using `fund_returns.value`, adjusted for same-day net flows in the upstream calculation; it is not profit, percentage return, or per-share NAV. Comparing funds requires compatible units and aligned observation dates.

The portfolio service compounds daily returns for cumulative period return. Its period dividend yield is recorded dividends during the interval divided by ending reported value, expressed as a percentage. This differs from the most recent dividend payment, an annualized yield, or a forward yield estimate.

Sources: [financial metric documentation](https://github.com/BYUSilverFund/sf-web-api/blob/dev/docs/chatbot-financial-routing.md#metric-and-source); [portfolio service](https://github.com/BYUSilverFund/sf-web-api/blob/dev/app/services/portfolio.py); [display formatting](https://github.com/BYUSilverFund/sf-web-app/blob/dev/src/lib/utils.ts); [metric tooltips](https://github.com/BYUSilverFund/sf-web-app/blob/dev/src/lib/tabletooltips.tsx).

## General explanations of displayed risk and performance metrics

- **Volatility:** variation in returns, commonly measured by their standard deviation.
- **Sharpe ratio:** excess return over a risk-free reference relative to volatility, using consistent periods.
- **Beta:** estimated sensitivity to benchmark excess returns; a regression slope, not a guarantee of future behavior.
- **Alpha:** regression intercept after accounting for benchmark exposure; it differs from simple fund-minus-benchmark return.
- **Tracking error:** variability of active returns, where active return means fund return minus benchmark return.
- **Information ratio:** average active return relative to tracking error.
- **Covariance:** how two return series move together; unlike correlation, it is not standardized to a fixed range.
- **Factor exposure:** sensitivity to a modeled source of return or risk; model estimates and forecasts are not realized outcomes.

Website-specific sources: [alpha/beta guide](https://silverfund.byu.edu/alpha-beta-guide); [metric tooltips](https://github.com/BYUSilverFund/sf-web-app/blob/dev/src/lib/tabletooltips.tsx); [covariance tool](https://github.com/BYUSilverFund/sf-web-app/blob/dev/src/app/covariance-matrix/page.tsx). These definitions explain concepts, not current readings or complete formulas for every view.

## Verified display convention: realized versus annualized

The website offers realized and annualized metric views. Its average-return calculation uses the arithmetic mean of available daily returns, multiplied by 252 in annualized mode. That differs from the cumulative period return and from a compound annual growth rate. Annualized statistics rescale historical measurements; they are not predictions or promised returns.

For an exact number, inspect the selected view and corresponding implementation: frontend transformations and backend summaries both contribute to presentation. Do not substitute a generic textbook formula for the actual displayed metric.

Sources: [display calculations](https://github.com/BYUSilverFund/sf-web-app/blob/dev/src/lib/RealizedVsAnnualizedCalculations.ts); [performance page](https://github.com/BYUSilverFund/sf-web-app/blob/dev/src/app/performance/page.tsx); [portfolio service](https://github.com/BYUSilverFund/sf-web-api/blob/dev/app/services/portfolio.py).

## Verified implementation boundary: total and active views

The portfolio service implements separate total-portfolio and active-portfolio summaries. The active view excludes the benchmark holding from value and uses active-return calculations. All Funds aggregation is another scope. Do not transfer a formula or a displayed figure between those views without checking the endpoint, denominator, range, and units.

Source: [portfolio service](https://github.com/BYUSilverFund/sf-web-api/blob/dev/app/services/portfolio.py).
