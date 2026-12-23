# Market basics and trading calendars

<!-- Content owner: API maintainers; source review: 2026-12-14; scope: shared foundational reference. Review changes against the linked primary sources. -->

## General market explanation: trading days versus calendar days

A trading day is a day when a specified market holds a trading session. Regular U.S. equity sessions generally occur Monday through Friday, excluding exchange holidays. Calendar days include weekends and holidays. A calendar weekday is therefore not necessarily a trading day, and a bank, university, or federal holiday calendar is not a substitute for the relevant exchange calendar.

Source: [NYSE trading hours and calendars](https://www.nyse.com/trade/hours-calendars). This is general U.S. equity context, not proof of the trading calendar for every Silver Fund asset.

## General market explanation: hours, holidays, and time zones

The usual NYSE core equity session is 9:30 a.m. to 4:00 p.m. Eastern Time. Scheduled early closes and full-day holidays alter that schedule. Premarket, after-hours, and other venue-specific sessions differ from the core session; their existence does not create a new completed regular-session closing value.

Use the named exchange's calendar for the relevant year and security. Observed holidays and exceptional closures require verification. Express times using a named time zone and daylight-saving-aware conversion. Other countries, bonds, futures, and continuously traded assets can follow different schedules.

Source: [NYSE trading hours and calendars](https://www.nyse.com/trade/hours-calendars). Specific upcoming or historical session status requires a calendar lookup rather than an assumption.

## General market explanation: why Friday data can be latest on Monday

For a dataset based on completed regular U.S. equity sessions, Friday can remain the most recent completed session on Monday morning. No regular equity session occurs over the weekend, and Monday's session may not have opened or finished. If Friday or Monday is an exchange holiday, the last completed session can be earlier still. This explains why the latest daily observation need not be today's date.

Source for session scheduling: [NYSE calendar](https://www.nyse.com/trade/hours-calendars). This is a conditional explanation, not confirmation of a particular Silver Fund record's freshness. Availability also depends on reporting and processing; see [dashboard date interpretation](dashboard-and-data.md#general-explanation-why-an-earlier-date-may-be-displayed).

## General explanation: the annualization convention

Financial models often use 252 trading days as an annualization convention. This is not a guarantee that every year or dataset contains exactly 252 sessions. A trading calendar determines actual sessions, while a dataset's row count measures available observations and may have gaps.

Silver Fund's website uses this convention in its [alpha/beta guide](https://silverfund.byu.edu/alpha-beta-guide) and [metric tooltips](https://github.com/BYUSilverFund/sf-web-app/blob/dev/src/lib/tabletooltips.tsx).

## General investment terminology

- **Stock/share:** an ownership interest in a company.
- **Ticker:** a market symbol identifying a security; verify exchange and share class when ambiguous.
- **Portfolio:** a collection of investments; **holding/position:** an individual investment exposure within it.
- **Price:** amount per unit; **market value:** quantity multiplied by the relevant price, subject to instrument and currency conventions.
- **Weight:** holding value divided by the stated portfolio total; confirm the denominator and date.
- **Dividend:** a distribution to shareholders; its cash amount differs from a yield percentage.
- **Return:** gain or loss relative to invested value over a defined period; **total return** generally includes distributions as well as price changes.
- **Benchmark:** a reference investment or index used for comparison.
- **Diversification:** spreading exposure across investments; it can reduce concentration risk but cannot remove all risk.
- **Liquidity:** ability to transact promptly without substantially moving price.

General references: [SEC Investor.gov stocks](https://www.investor.gov/introduction-investing/investing-basics/investment-products/stocks) and [glossary](https://www.investor.gov/introduction-investing/investing-basics/glossary). Dashboard metric definitions require the more specific implementation context in [dashboard and data](dashboard-and-data.md).


## Reviewed NYSE scheduled session dates, 2026–2028

The existing PostgreSQL calendar records observed dates and may end before today. The API also carries the NYSE-published 2026–2028 holiday and early-close schedule, reviewed December 23, 2026, as a bounded fallback for scheduled U.S. cash-equity sessions. A missing database row does not negate an independently verified scheduled trading day. Early-close days are still trading days. Observed holidays, including the 2027 Juneteenth and Christmas observances, must use published dates rather than a bank calendar or a weekday-only guess.

Source: [NYSE holidays and trading hours](https://www.nyse.com/trade/hours-calendars); [NYSE/ICE published 2026–2028 calendar](https://ir.theice.com/press/news-details/2025/NYSE-Group-Announces-2026-2027-and-2028-Holiday-and-Early-Closings-Calendar/default.aspx).

This determines the published schedule, not live market status, unscheduled closures, every asset/exchange calendar, or portfolio freshness. Table observations and schedule conflicts must be surfaced instead of silently choosing a source. Unreviewed years have no schedule fallback. Keep the source, year bounds and reviewed exception dates together during future reviews; do not extend them by guessing.
