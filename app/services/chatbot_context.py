"""Bounded entity context, never prior answers as financial evidence."""

import re
from dataclasses import dataclass
from app.funds import normalize_fund
from app.services import chatbot_knowledge as knowledge
from app.services.chatbot_research import purchase_question, requested_tickers


# Reviewed names for the current research corpus; other explicit tickers work too.
ALIASES = {
    "CELH": ("Celsius Holdings", "Celsius", "celsisus", "celsisu", "celsusi"),
    "APH": ("Amphenol",),
    "UBER": ("Uber", "Uber Technologies"),
    "UNH": ("UnitedHealth", "UnitedHealth Group"),
    "CPAY": ("Corpay",),
    "DELL": ("Dell", "Dell Technologies"),
    "KLAC": ("KLA",),
    "GAP": ("Gap", "The Gap"),
    "KNSL": ("Kinsale",),
    "FLO": ("Flowers Foods",),
}


def subjects(question):
    found = requested_tickers(question)
    found -= {"DCF", "WACC", "TSR", "PDF", "PPTX", "XLSX", "EPS", "EBITDA", "IT"}
    found -= set(
        "HIGHEST LARGEST BIGGEST TOP VALUES VALUE STOCKS LIST ALL THEM EVERYTHING EVERY ONE REASON REASONS RATIONALE IDEA INVESTMENT WHY DID DO DOES WE YOU ME MY HOLD HOLDS HILD OWN OWNS LOOK AT THE DATABASE DATABSE HAVE HAS WHICH FIND SHOW MAIN VALUATION MODEL PLEASE GIVE TELL OF ITS IT THAT THIS WAS WERE HOW WHEN GRAD QUANT UNDERGRAD BRIGHAM CAPITAL PAPER HOLDINGS HOLDING STOCK RESEARCH THESIS THESis POINTS ABOUT BOUGHT BUY PURCHASED INVESTED".upper().split()
    )
    found.update(
        value.upper()
        for value in re.findall(r"\$([A-Za-z][A-Za-z0-9.-]{0,19})", question)
    )
    for ticker, names in ALIASES.items():
        for name in names:
            if re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", question, re.I):
                found.discard(name.upper())
                found.add(ticker)
    return sorted(found)[:8]


def canonical_fund(value):
    return (
        None
        if value in (None, "all_funds", "All Funds", "All funds")
        else normalize_fund(value)
    )


@dataclass(frozen=True)
class Resolution:
    question: str
    subjects: list[str]
    clarification: str | None = None
    intent: str | None = None
    general: bool = False


def resolve(question, context, fund):
    recent = [
        t for t in context[-6:] if canonical_fund(t.get("fund")) == canonical_fund(fund)
    ]
    previous = recent[-1] if recent else {}
    if re.fullmatch(r"\s*what about the other fund[?.!]?\s*", question, re.I):
        if previous.get("topic") == "funds":
            return Resolution(
                "Explain the differences between Grad, Undergrad, and Quant educational tracks",
                [],
                general=True,
            )
        return Resolution(
            question,
            [],
            "Which fund do you mean? Change the fund selector for its private research or financial data, or select All Funds for a comparison.",
        )
    dates = bool(
        re.search(
            r"^\s*(?:why|(?:please )?explain(?: in detail)? why)\b.*(?:date|updat|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b)",
            question,
            re.I,
        )
    )
    explanation = bool(
        re.fullmatch(
            r"\s*(?:what does (?:that|it) mean|how is (?:that|it) calculated)[?.!]?\s*",
            question,
            re.I,
        )
    )
    if (dates or explanation) and not re.search(
        r"\b(?:buy|bought|sell|sold|target|recommend|recommendation|thesis)\b",
        question,
        re.I,
    ):
        if explanation and not previous.get("metric") and not previous.get("topic"):
            return Resolution(question, [], "Which metric or concept do you mean?")
        hints = {
            k: previous[k]
            for k in ("topic", "metric", "as_of", "start_date", "end_date")
            if previous.get(k)
        }
        import json

        suffix = (
            "\nUnverified reference hints (not financial evidence): "
            + json.dumps(hints)
            if hints
            else ""
        )
        # Keep company subjects as metadata, but never use their old targets or values.
        return Resolution(
            ("Explain data dates and freshness. " if dates else "") + question + suffix,
            previous.get("subjects", []),
            general=True,
        )
    if knowledge.general_question(question):
        return Resolution(question, [], general=True)
    if re.fullmatch(
        r"\s*(?:all(?: of them)?|all of those|every one|everything)[.!?]?\s*",
        question,
        re.I,
    ):
        recent = [
            turn
            for turn in context[-6:]
            if canonical_fund(turn.get("fund")) == canonical_fund(fund)
        ]
        if recent and recent[-1].get("intent") == "holdings":
            return Resolution("List all holdings", [], intent="holdings")
        return Resolution(
            question, [], "All of what? Please specify holdings, trades, or research."
        )
    explicit = subjects(question)
    if explicit:
        suffix = "; ".join(explicit)
        resolved = (
            question
            if all(
                re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", question, re.I)
                for t in explicit
            )
            else f"{question} ({suffix})"
        )
        return Resolution(resolved, explicit)
    # A new name may exist in the source-reviewed catalog without appearing in
    # this legacy alias list. Defer identity to retrieval, never guess a ticker.
    named = re.search(r"\b(?:for|about|of)\s+(.+?)[?.!]*$", question, re.I)
    if (
        named
        and not re.search(
            r"\b(?:it|its|that|this|them|those|the company|the stock)\b", named[1], re.I
        )
        and re.search(
            r"thesis|target price|price target|investment case", question, re.I
        )
    ):
        return Resolution(question, [], intent="research_discovery")
    # An unresolved purchase subject must never fall through to broad research
    # retrieval, where another company can win on generic thesis keywords.
    if purchase_question(question) and not re.search(
        r"\b(?:it|that|this company|the company|the stock)\b", question, re.I
    ):
        return Resolution(
            question, [], "Which company do you mean? Please name its ticker."
        )
    followup = bool(
        re.search(
            r"\b(?:that|it|its|this company|the company|the stock|the model|target prices?|price targets?|thesis|valuation model)\b",
            question,
            re.I,
        )
    )
    if not followup or re.search(r"\b(?:all|across|every)\b", question, re.I):
        return Resolution(question, [])
    scoped = [
        turn
        for turn in context[-6:]
        if canonical_fund(turn.get("fund")) == canonical_fund(fund)
    ]
    previous = scoped[-1].get("subjects", []) if scoped else []
    if len(previous) == 1:
        return Resolution(f"{question} ({previous[0]})", list(previous))
    message = (
        f"Do you mean {' or '.join(previous)}? Please name the company."
        if previous
        else "Which company do you mean? Please name its ticker."
    )
    return Resolution(question, [], message)
