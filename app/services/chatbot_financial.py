"""Bounded read-only financial lookups that do not need model-guessed dates."""

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import text

from app.db import engine
from app.funds import FUND_ALIASES
from app.utils import get_account_id_from_name


def get_latest_dividends(fund: str, ticker: str | None = None) -> dict:
    """Positive recorded dividends on the latest available date for this fund."""
    with engine.connect() as connection:
        rows = (
            connection.execute(
                text("""
            WITH received AS (
                SELECT date, ticker, shares, dividends_per_share, dividends,
                       MAX(date) OVER () AS latest_date
                FROM holding_returns
                WHERE client_account_id = :account_id
                  AND dividends > 0 AND date <= CURRENT_DATE
                  AND (:ticker IS NULL OR ticker = :ticker)
            )
            SELECT date, ticker, shares, dividends_per_share, dividends
            FROM received WHERE date = latest_date
            ORDER BY ticker ASC LIMIT 51
        """),
                {"account_id": get_account_id_from_name(fund), "ticker": ticker},
            )
            .mappings()
            .all()
        )
    return {
        "fund": fund,
        "ticker": ticker,
        "date": rows[0]["date"] if rows else None,
        "dividends": [dict(row) for row in rows[:50]],
        "truncated": len(rows) > 50,
    }


FUND_VALUE_MAX_AGE_DAYS = 7


def latest_fund_value(fund: str) -> dict:
    """Read the latest finite reported value for one explicit fund; never guess dates."""
    with engine.connect() as connection:
        rows = (
            connection.execute(
                text("""
                SELECT date, value, CURRENT_DATE AS reference_date
                FROM fund_returns
                WHERE client_account_id = :account_id AND date <= CURRENT_DATE
                  AND value IS NOT NULL
                  AND value::text NOT IN ('NaN', 'Infinity', '-Infinity')
                ORDER BY date DESC LIMIT 2
                """),
                {"account_id": get_account_id_from_name(fund)},
            )
            .mappings()
            .all()
        )
    if not rows:
        return {"fund": fund, "status": "unavailable"}
    row = rows[0]
    value = Decimal(str(row["value"]))
    if not value.is_finite() or (len(rows) > 1 and rows[1]["date"] == row["date"]):
        raise ValueError("Latest fund value is invalid or ambiguous")
    return {
        "fund": fund,
        "value": value,
        "as_of_date": row["date"],
        "status": "stale"
        if row["date"] < row["reference_date"] - timedelta(days=FUND_VALUE_MAX_AGE_DAYS)
        else "available",
    }


def compare_fund_values() -> dict:
    """Compare dashboard-reported values on one recent common date, never mixed dates."""
    funds = tuple(FUND_ALIASES)
    parameters = {}
    placeholders = []
    for index, fund in enumerate(funds):
        parameters[f"fund{index}"] = fund
        parameters[f"account{index}"] = get_account_id_from_name(fund)
        placeholders.append(f"(:fund{index}, :account{index})")
    query = text(
        """
        WITH allowed(fund, account_id) AS (VALUES """
        + ",".join(placeholders)
        + """),
        latest AS (
            SELECT a.fund, a.account_id, MAX(f.date) AS latest_date
            FROM allowed a LEFT JOIN fund_returns f
              ON f.client_account_id = a.account_id AND f.date <= CURRENT_DATE
             AND f.value IS NOT NULL
             AND f.value::text NOT IN ('NaN', 'Infinity', '-Infinity')
            GROUP BY a.fund, a.account_id
        )
        SELECT l.fund, l.latest_date, f.date, f.value,
               CURRENT_DATE AS reference_date
        FROM latest l LEFT JOIN fund_returns f
          ON f.client_account_id = l.account_id
         AND f.date BETWEEN CURRENT_DATE - 7 AND CURRENT_DATE
         AND f.value IS NOT NULL
         AND f.value::text NOT IN ('NaN', 'Infinity', '-Infinity')
        ORDER BY l.fund, f.date DESC
    """
    )
    with engine.connect() as connection:
        rows = connection.execute(query, parameters).mappings().all()
    if not rows:
        raise RuntimeError("Fund comparison returned no coverage metadata")
    reference_date = rows[0]["reference_date"]
    cutoff = reference_date - timedelta(days=FUND_VALUE_MAX_AGE_DAYS)
    coverage = {}
    values = {fund: {} for fund in funds}
    for row in rows:
        latest = row["latest_date"]
        coverage[row["fund"]] = {
            "fund": row["fund"],
            "latest_date": latest,
            "status": "unavailable"
            if latest is None
            else ("stale" if latest < cutoff else "included"),
        }
        if row["date"] is not None:
            values[row["fund"]][row["date"]] = Decimal(str(row["value"]))
    eligible = [fund for fund in funds if coverage[fund]["status"] == "included"]
    common = (
        set.intersection(*(set(values[fund]) for fund in eligible))
        if eligible
        else set()
    )
    as_of = max(common) if common else None
    ranking = (
        sorted(
            ({"fund": fund, "value": values[fund][as_of]} for fund in eligible),
            key=lambda row: row["value"],
            reverse=True,
        )
        if as_of
        else []
    )
    status = (
        "insufficient_data"
        if len(eligible) < 2
        else "no_common_date"
        if not common
        else "complete"
        if len(eligible) == len(funds)
        else "partial"
    )
    return {
        "metric": "reported_portfolio_value",
        "definition": "fund_returns.value: ending account value minus same-day net deposits/withdrawals; not per-share NAV, return, profit, or largest holding",
        "currency_note": "Stored reporting units; currency metadata is unavailable. No currency conversion or verified common currency is implied.",
        "reference_date": reference_date,
        "as_of_date": as_of,
        "max_age_days": FUND_VALUE_MAX_AGE_DAYS,
        "comparison_status": status,
        "coverage": [coverage[fund] for fund in funds],
        "ranking": ranking,
        "leaders": [
            row["fund"] for row in ranking if row["value"] == ranking[0]["value"]
        ]
        if len(ranking) >= 2
        else [],
        "scope_note": "Ranking covers included funds only. Excluded funds cannot be claimed smaller. All ranked values use the same date.",
    }


# Reviewed 2026-12-23 against NYSE/ICE's published 2026–2028 calendar:
# https://ir.theice.com/press/news-details/2025/NYSE-Group-Announces-2026-2027-and-2028-Holiday-and-Early-Closings-Calendar/default.aspx
# Scheduled NYSE core U.S. cash-equity sessions only; not live exchange status.
NYSE_SCHEDULE_SOURCE = "https://www.nyse.com/trade/hours-calendars"
NYSE_HOLIDAYS = {
    2026: "01-01 01-19 02-16 04-03 05-25 06-19 07-03 09-07 11-26 12-25",
    2027: "01-01 01-18 02-15 03-26 05-31 06-18 07-05 09-06 11-25 12-24",
    # No New Year's Day observance in 2028: January 1 falls on Saturday.
    2028: "01-17 02-21 04-14 05-29 06-19 07-04 09-04 11-23 12-25",
}
NYSE_EARLY_CLOSES = {
    "2026-11-27",
    "2026-12-24",
    "2027-11-26",
    "2028-07-03",
    "2028-11-24",
}


def published_nyse_session(day):
    """Bounded reviewed schedule, never weekday-only inference or live status."""
    if day.year not in NYSE_HOLIDAYS:
        return None
    scheduled = (
        day.weekday() < 5
        and day.strftime("%m-%d") not in NYSE_HOLIDAYS[day.year].split()
    )
    return {
        "date": day.isoformat(),
        "market": "NYSE U.S. cash-equity core session",
        "scheduled_trading_day": scheduled,
        "early_close": day.isoformat() in NYSE_EARLY_CLOSES,
        "source": NYSE_SCHEDULE_SOURCE,
        "reviewed_on": "2026-12-23",
        "coverage_years": [2026, 2027, 2028],
        "limitations": "Published schedule only; unscheduled closures, live open/closed status and portfolio processing are not verified. Does not establish other exchanges or asset calendars.",
    }


def calendar_context(requested_dates, *, portfolio_as_of=None, now=None):
    """Read the existing date-only session index, never infer close times/holidays."""
    from datetime import date

    clock = server_clock(now)
    market_today = date.fromisoformat(clock["market_date"])
    context = {
        **clock,
        "source": "public.calendar",
        "published_nyse_schedule": [
            schedule
            for day in sorted(set(requested_dates) | {market_today})
            if (schedule := published_nyse_session(day)) is not None
        ],
        "portfolio_as_of": portfolio_as_of.isoformat() if portfolio_as_of else None,
        "limitations": (
            "Rows verify recorded trading-session dates only; no exchange, close time, "
            "early-close schedule or maintenance timestamp is stored. Missing rows mean "
            "not recorded, not a verified holiday or closure. A recorded date is not proof "
            "the session has closed or portfolio processing completed. Do not diagnose "
            "reporting delays or call the portfolio current from calendar coverage. Counts "
            "after portfolio as-of measure recorded rows, not overdue updates or completed sessions."
        ),
    }
    try:
        with engine.connect() as connection:
            # Applies only to this transaction; pool rollback clears it on return.
            connection.execute(text("SET TRANSACTION READ ONLY"))
            row = (
                connection.execute(
                    text("""
                SELECT COUNT(*) AS recorded_dates,
                       MIN(date) AS coverage_start, MAX(date) AS coverage_end,
                       MAX(date) FILTER (WHERE date <= :market_today) AS latest_recorded_date,
                       COUNT(*) FILTER (WHERE date = :market_today) > 0 AS market_date_recorded,
                       COALESCE(ARRAY_AGG(date ORDER BY date) FILTER
                         (WHERE date = ANY(CAST(:requested_dates AS date[]))), ARRAY[]::date[]) AS matched_dates,
                       COUNT(*) FILTER (WHERE date > CAST(:portfolio_as_of AS date)
                         AND date <= :market_today) AS recorded_dates_after_portfolio
                FROM public.calendar
                """),
                    {
                        "market_today": market_today,
                        "requested_dates": sorted(set(requested_dates)),
                        "portfolio_as_of": portfolio_as_of,
                    },
                )
                .mappings()
                .one()
            )
        context.update(dict(row))
        context["status"] = "available" if row["recorded_dates"] else "empty"
        context["requested_dates_not_recorded"] = sorted(
            set(requested_dates) - set(row["matched_dates"])
        )
        if portfolio_as_of is None:
            context["recorded_dates_after_portfolio"] = None
    except Exception:
        # Never export driver messages, connection configuration or SQL results.
        context["status"] = "unavailable"
    return context


def server_clock(now=None):
    """Use the server instant, with an explicit market-date timezone."""
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    now = now or datetime.now(timezone.utc)
    return {
        "server_time_utc": now.astimezone(timezone.utc).isoformat(),
        "market_date": now.astimezone(ZoneInfo("America/New_York")).date().isoformat(),
        "market_date_timezone": "America/New_York",
    }


def calendar_intent(question):
    """Parse whole date/session questions and their conjunctions, not keywords.

    Requiring the complete input to match keeps company/portfolio requests out
    of this deterministic route, including appended mixed-intent clauses.
    """
    import re

    q = question.lower().replace("’", "'")
    q = re.sub(r"\bwhat's\b", "what is", q)
    q = re.sub(r"\btoday's\b", "todays", q)
    q = re.sub(r"trading-day", "trading day", q)
    q = " ".join(re.sub(r"[?,.!;:]", " ", q).split())
    q = re.sub(
        r"^(?:can|could|would) you (?:please )?(?:tell me|check|confirm) ", "", q
    )
    q = re.sub(r"^(?:please )?(?:tell me )?", "", q)
    q = re.sub(r" please$", "", q)
    date_clause = (
        r"(?:todays date|what is (?:today(?:s date)?|the date(?: today)?)|"
        r"what (?:date|day) is (?:it(?: today)?|today)|"
        r"what is the day today|what day of (?:the )?week is (?:it(?: today)?|today))"
    )
    session_clause = (
        r"is (?:today|it|this) (?:a |an )?trading (?:day|session)(?: today)?"
    )
    join = r"\s+(?:(?:and(?: also)?|also|then)\s+)?"
    if re.fullmatch(date_clause, q):
        return "date"
    if re.fullmatch(session_clause, q) or re.fullmatch(
        rf"(?:{date_clause}{join}{session_clause}|{session_clause}{join}{date_clause})",
        q,
    ):
        return "session"
    return None


def calendar_answer(question, *, local=False):
    """Routine date/session questions need no model or company clarification."""
    from datetime import date

    intent = calendar_intent(question)
    if intent is None:
        return None
    if intent == "date":
        clock = server_clock()
        day = date.fromisoformat(clock["market_date"])
        return f"Today is **{day.strftime('%A, %B %d, %Y')}** (New York time)."
    result = (
        {**server_clock(), "status": "unavailable"} if local else calendar_context([])
    )
    day = date.fromisoformat(result["market_date"])
    today = day.strftime("%A, %B %d, %Y")
    schedule = None if local else published_nyse_session(day)
    if (
        schedule
        and not schedule["scheduled_trading_day"]
        and result.get("market_date_recorded")
    ):
        return f"Today is **{today}** (New York time). The database records a session, but the published NYSE schedule lists a non-trading day; these sources disagree, so I cannot confirm the session status."
    if result.get("status") == "available" and result.get("market_date_recorded"):
        return (
            f"Yes—today is **{today}** (New York time), and the database calendar lists it as a trading date. "
            "That confirms the date, not whether the session is open now or has finished."
        )
    if schedule:
        answer = (
            f"Yes—today, **{today}**, is a scheduled NYSE U.S. equity trading day"
            + (" with an early close" if schedule["early_close"] else "")
            if schedule["scheduled_trading_day"]
            else f"No—today, **{today}**, is not a scheduled NYSE U.S. equity trading day"
        )
        note = (
            f"The database calendar ends on **{result['coverage_end']}**; that is separate from whether today's portfolio data has arrived."
            if result.get("status") == "available"
            and result.get("coverage_end")
            and result["coverage_end"] < day
            else "This published schedule does not establish live market status or portfolio-data freshness."
        )
        return f"{answer} ([NYSE calendar]({NYSE_SCHEDULE_SOURCE})). {note}"
    if result.get("status") == "available" and result.get("coverage_end"):
        end = result["coverage_end"]
        return (
            f"Today is **{today}** (New York time). "
            f"The database calendar only records dates through **{end}**, so I cannot determine today's trading-day status from it."
            if end < day
            else f"Today is **{today}** (New York time). The calendar has no row for today; its date-only records do not establish whether this is a non-trading day or missing data."
        )
    return f"Today is **{today}** (New York time). The trading calendar is unavailable or empty, so I cannot verify whether today is a trading day."
