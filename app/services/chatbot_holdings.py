"""Read-only, dated holding checks independent of research retrieval and models."""

import re
from decimal import Decimal
from sqlalchemy import text
from app.db import engine
from app.services.chatbot_knowledge import record_hint
from app.utils import get_account_id_from_name


def combined_question(question):
    """Recognize an explicit position check plus a separate purchase/thesis question."""
    clauses = re.split(r"\b(?:and|also)\b|[?;]", question, flags=re.I)
    return any(holding_question(clause) for clause in clauses) and bool(
        re.search(
            r"\bwhy\b.*\b(?:buy|bought|purchase|purchased|invest|invested)\b|\b(?:thesis|investment case)\b",
            question,
            re.I,
        )
    )


def ranking_question(question):
    return bool(
        re.search(r"\b(?:holdings?|positions?|stocks?)\b", question, re.I)
        and re.search(r"\b(?:highest|largest|biggest|top)\b", question, re.I)
        and not re.search(
            r"\b(?:why|thesis|target|valuation|returns?|dividends?|risk|performance|cost|price|research|documents?)\b",
            question,
            re.I,
        )
    )


def holding_question(question):
    if ranking_question(question):
        return True
    return bool(
        re.search(
            r"\b(?:hold|holds|hild|own|owns|holding|holdings|positions?)\b",
            question,
            re.I,
        )
    ) and not bool(
        re.search(
            r"\b(?:why|thesis|target|valuation|return|dividend|risk|performance|value|doing|compare|cost|price)\b",
            question,
            re.I,
        )
    )


def answer(question, subjects, fund):
    if not fund:
        return "Select a fund so I can check its latest recorded holdings."
    if ranking_question(question):
        return highest_value_holdings(fund)
    if not subjects and (
        re.search(r"\b(?:all|holdings|positions)\b", question, re.I)
        or re.fullmatch(
            r"\s*(?:what|which stocks?)\s+(?:do|does)\s+(?:we|the fund|grad)\s+(?:hold|own)[?.]?\s*",
            question,
            re.I,
        )
    ):
        return list_holdings(fund)
    if len(subjects) != 1:
        return "Which company should I check in the portfolio database? Please name its ticker."
    ticker = subjects[0]
    with engine.connect() as connection:
        row = (
            connection.execute(
                text("""
            WITH latest AS (
                SELECT MAX(date) AS as_of FROM holding_returns
                WHERE client_account_id = :account_id
            )
            SELECT latest.as_of, COUNT(h.ticker) AS records,
                   SUM(h.shares) AS shares
            FROM latest LEFT JOIN holding_returns h
              ON h.date = latest.as_of AND h.client_account_id = :account_id
             AND UPPER(h.ticker) = :ticker
            GROUP BY latest.as_of
        """),
                {"account_id": get_account_id_from_name(fund), "ticker": ticker},
            )
            .mappings()
            .one()
        )
    date = row["as_of"]
    record_hint(dict(row), "get_all_holdings_summary")
    label = fund.replace("_", " ").title()
    if date is None:
        return f"The portfolio database has no dated holdings for {label}, so I cannot confirm whether it holds {ticker}."
    if not row["records"]:
        return f"{ticker} is not listed in {label}'s latest recorded holdings, dated {date}. This describes that database snapshot, not live holdings."
    if row["shares"] is None:
        return f"{ticker} appears in {label}'s holdings on {date}, but its share quantity is missing, so I cannot confirm an open position."
    shares = Decimal(str(row["shares"]))
    if not shares.is_finite():
        raise ValueError("Invalid holding quantity")
    if shares == 0:
        return f"{label} recorded zero shares of {ticker} as of {date}; that snapshot does not show an open position."
    kind = "long" if shares > 0 else "short"
    return f"Yes. {label}'s portfolio database records a {kind} position of {abs(shares):,f} shares of {ticker} as of {date}. This is the latest recorded snapshot, not live holdings."


def list_holdings(fund):
    """List nonzero positions from one fund's latest snapshot, without model calls."""
    with engine.connect() as connection:
        rows = (
            connection.execute(
                text("""
            WITH latest AS (
                SELECT MAX(date) AS as_of FROM holding_returns
                WHERE client_account_id = :account_id
            )
            SELECT latest.as_of, h.ticker, SUM(h.shares) AS shares
            FROM latest LEFT JOIN holding_returns h
              ON h.date = latest.as_of AND h.client_account_id = :account_id
            GROUP BY latest.as_of, h.ticker
            ORDER BY h.ticker
        """),
                {"account_id": get_account_id_from_name(fund)},
            )
            .mappings()
            .all()
        )
    record_hint(dict(rows[0]) if rows else {}, "get_all_holdings_summary")
    label = fund.replace("_", " ").title()
    if not rows or rows[0]["as_of"] is None:
        return f"The portfolio database has no dated holdings for {label}."
    lines = []
    for row in rows:
        if row["ticker"] is None:
            continue
        ticker = str(row["ticker"]).replace("|", "\\|").replace("\n", " ")
        if row["shares"] is None:
            lines.append(f"| {ticker} | Not supplied | Cannot confirm open position |")
            continue
        shares = Decimal(str(row["shares"]))
        if not shares.is_finite():
            raise ValueError("Invalid holding quantity")
        if shares:
            lines.append(
                f"| {ticker} | {abs(shares):,f} | {'Long' if shares > 0 else 'Short'} |"
            )
    if not lines:
        return f"{label}'s latest recorded holdings, dated {rows[0]['as_of']}, show no nonzero positions."
    return "\n".join(
        [
            f"{label}'s recorded holdings as of {rows[0]['as_of']}:",
            "",
            "| Ticker | Shares | Position |",
            "| --- | --- | --- |",
            *lines,
            "",
            "This is the latest recorded database snapshot, not live holdings. Zero-share positions are omitted.",
        ]
    )


def highest_value_holdings(fund):
    """Rank known recorded values on the same snapshot used for holdings lists."""
    with engine.connect() as connection:
        rows = (
            connection.execute(
                text("""
            WITH latest AS (
                SELECT MAX(date) AS as_of FROM holding_returns
                WHERE client_account_id = :account_id
            )
            SELECT latest.as_of, h.ticker,
                   CASE WHEN COUNT(h.shares) = COUNT(h.ticker)
                        THEN SUM(h.shares) END AS shares,
                   CASE WHEN COUNT(h.value) = COUNT(h.ticker)
                        THEN SUM(h.value) END AS value
            FROM latest LEFT JOIN holding_returns h
              ON h.date = latest.as_of AND h.client_account_id = :account_id
            GROUP BY latest.as_of, h.ticker
        """),
                {"account_id": get_account_id_from_name(fund)},
            )
            .mappings()
            .all()
        )
    record_hint(dict(rows[0]) if rows else {}, "get_all_holdings_summary")
    label = fund.replace("_", " ").title()
    if not rows or rows[0]["as_of"] is None:
        return f"The portfolio database has no dated holdings for {label}."
    ranked = []
    missing = 0
    for row in rows:
        if row["ticker"] is None:
            continue
        shares = Decimal(str(row["shares"])) if row["shares"] is not None else None
        if shares is not None and not shares.is_finite():
            raise ValueError("Invalid holding quantity")
        if shares == 0:
            continue
        value = Decimal(str(row["value"])) if row["value"] is not None else None
        if shares is None or value is None or not value.is_finite():
            missing += 1
            continue
        ranked.append((str(row["ticker"]), value))
    ranked.sort(key=lambda item: (-item[1], item[0]))
    if not ranked:
        return f"No nonzero holdings with verifiable recorded values are available for {label} as of {rows[0]['as_of']}."
    lines = [
        f"{label}'s highest-value holdings as of {rows[0]['as_of']} (up to 10):",
        "",
        "| Rank | Ticker | Recorded value |",
        "| --- | --- | --- |",
    ]
    for index, (ticker, value) in enumerate(ranked[:10], 1):
        ticker = ticker.replace("|", "\\|").replace("\n", " ")
        lines.append(f"| {index} | {ticker} | ${value:,.2f} |")
    lines += [
        "",
        "Ranked by recorded position value, highest first. Short positions retain their signed values. This is the latest recorded database snapshot, not live prices.",
    ]
    if missing:
        lines.append(
            f"{missing} position(s) have missing or invalid quantities/values and cannot be ranked; this ranking covers available values only."
        )
    return "\n".join(lines)
