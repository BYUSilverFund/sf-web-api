"""Small versioned Markdown reference set, never private research evidence."""

from contextvars import ContextVar
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1] / "knowledge"
FILES = (
    "silverfund-overview.md",
    "funds-and-teams.md",
    "investment-research.md",
    "market-basics.md",
    "dashboard-and-data.md",
    "common-questions.md",
)
MAX_FILE_CHARS = 16000
MAX_TOTAL_CHARS = 40000
MAX_CONTEXT_CHARS = 9000
# Internal per-request capture: reference text and tool metadata, never answer prose.
CAPTURE = ContextVar("knowledge_capture", default=None)
TOPICS = {
    "market_calendar": r"trading days?|trading sessions?|holidays?|market hours?|market clos(?:e|es|ing)|weekends?|friday|monday|calendar",
    "data_dates": r"dates?|fresh|updated?|updating|as.of|latest available|stale|delay",
    "funds": r"grad|undergrad|quant|teams?|classes|join|apply|operations?|silver fund|organization",
    "research": r"research|valuation|cash flow|thesis|recommendation|price target|target price|backtest|fundamental",
    "metrics": r"performance|returns?|volatility|sharpe|beta|alpha|tracking error|information ratio|dividend|yield|weight|covariance|factor|calculated|terminology|ticker|liquidity|diversification|holdings?|positions?",
    "website": r"website|dashboard|csv|cohort|tabs?|filters?|benchmark",
}
METRICS = (
    "dividend yield",
    "tracking error",
    "information ratio",
    "portfolio value",
    "price target",
    "target price",
    "sharpe ratio",
    "volatility",
    "beta",
    "alpha",
    "total return",
    "return",
    "dividends",
    "holdings",
    "positions",
    "weight",
)


def topic(question):
    return next(
        (k for k, pattern in TOPICS.items() if re.search(pattern, question, re.I)), None
    )


def metric(question):
    return next(
        (m for m in METRICS if re.search(r"\b" + re.escape(m) + r"\b", question, re.I)),
        None,
    )


def general_question(question):
    """Conservative educational routing; mixed/specific financial requests stay guarded."""
    q = question.strip().lower()
    if re.search(r"\b(?:manual|memo|document|worksheet|policy)\b", q):
        return False
    calendar_date = r"(?:today|\d{4}-\d{2}-\d{2}|(?:january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|oct|nov|dec) \d{1,2},? \d{4})"
    if re.fullmatch(
        rf"(?:is|was) {calendar_date} (?:a |an )?(?:trading day|trading session|market holiday)[?.!]*",
        q,
    ) or re.fullmatch(
        rf"(?:what time (?:does|did)|when (?:does|did)) (?:the )?market close(?: on)? {calendar_date}[?.!]*",
        q,
    ):
        return True
    # Full-match concept pairs only: company names, actual quotes, and mixed
    # recommendation requests must still take the evidence-protected lane.
    if re.fullmatch(
        r"(?:what is (?:the )?difference between|explain the difference between|compare) "
        r"(?:a |the )?(?:price target|target price) (?:and|versus|vs\.?) (?:a |the )?market price[?.!]*"
        r"|(?:what is (?:the )?difference between|explain the difference between|compare) "
        r"(?:a |the )?market price (?:and|versus|vs\.?) (?:a |the )?(?:price target|target price)[?.!]*",
        q,
    ):
        return True
    if q.startswith("compare") and not re.search(
        r"\b(?:track|tracks|class|classes|educational|differ|differences)\b", q
    ):
        return False
    if re.search(
        r"\b(?:manual|memo|document|policy|performance|performed|earned|holdings|positions|returns?|dividends?|yield|volatility|beta|alpha|sharpe|tracking error|information ratio|growth|aum|balance|profits?)\b",
        q,
    ) and re.search(
        r"\b(?:grad|undergrad|quant|silver fund|brigham capital|fund)\b", q
    ):
        return False
    if re.search(
        r"\$[a-z]|\b(?:buy|bought|sell|sold|should|recommend|recommendation for|our|we|my|current|today|ytd|year.to.date|trailing|target for|target of)\b",
        q,
    ):
        return False
    if re.search(
        r"\b(?:and|also|then)\s+(?:give|show|list|tell|compare|what|which|calculate)\b",
        q,
    ):
        return False
    if re.search(
        r"\b(?:according to|in the (?:manual|memo|document)|fund policy|fund.s (?:return|performance|target|holdings))\b",
        q,
    ):
        return False
    # An explicit company/ticker blocks educational classification. Fund names
    # and common financial abbreviations are not company identities here.
    caps = set(re.findall(r"\b[A-Z]{2,10}\b", question))
    caps -= {
        "BYU",
        "DCF",
        "WACC",
        "EPS",
        "EBITDA",
        "CSV",
        "MBA",
        "MACC",
        "ETF",
        "NYSE",
        "WHAT",
        "IS",
        "WHY",
        "HOW",
    }
    if re.search(
        r"\b(?:for|of)\s+(?!a\b|an\b|the\b|investing\b|investment\b|research\b|trading\b|data\b|silver fund\b)[a-z]+(?:[ '’]s)?\s+(?:price target|target price|valuation|thesis|holdings|return)",
        q,
    ):
        return False
    if re.search(
        r"['’]s\s+(?:price target|target price|return|holdings|performance|valuation)",
        q,
    ):
        return False
    if caps:
        return False
    if re.match(
        r"^(?:why\b.*(?:date|updat|friday|monday|data|market)|why\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\b)",
        q,
    ):
        return True
    if re.search(
        r"\b(?:website|dashboard|silver fund|grad|undergrad|quant|teams?|students?|organization|trading days?|market holidays?|market hours)\b",
        q,
    ) and re.match(
        r"^(?:what|how|why|when|explain|describe|tell me|difference|compare)\b", q
    ):
        return not bool(
            re.search(
                r"\b(?:highest|largest|best|hold|holds|own|owns|stocks|value|profit|earned|performed|price|targets?)\b",
                q,
            )
        )
    concept = (
        r"(?:investment research|financial analysis|fundamental analysis|quantitative research|"
        r"valuation|discounted cash flow|dcf|backtesting|backtest|investment thesis|thesis|"
        r"price targets?|target prices?|recommendations?|trading days?|market holidays?|"
        r"market hours|dividend yield|dividends?|tracking error|information ratio|"
        r"sharpe ratio|volatility|alpha|beta|total return|returns?|portfolio value|"
        r"holdings?|positions?|portfolio weights?|weights?|covariance|factor exposure|"
        r"ticker|liquidity|diversification|annualization|benchmark)"
    )
    return bool(
        re.fullmatch(
            rf"(?:what (?:is|are)|define|explain|describe|tell me about|how (?:is|are|does)) (?:a |an |the )?{concept}"
            r"(?: mean| work| calculated| conducted| used| in simple terms| formula| definition)?[?.!]*",
            q,
        )
    )


@lru_cache(maxsize=1)
def documents():
    if ROOT.is_symlink():
        raise ValueError("Knowledge directory must not be a symlink")
    result = {}
    for name in FILES:
        path = ROOT / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Missing or unsafe knowledge file: {name}")
        text = path.read_text(encoding="utf-8").strip()
        if (
            not text.startswith("# ")
            or not sections(text)
            or len(text) > MAX_FILE_CHARS
        ):
            raise ValueError(f"Invalid knowledge file: {name}")
        result[name] = text
    if sum(map(len, result.values())) > MAX_TOTAL_CHARS:
        raise ValueError("Knowledge collection exceeds reviewed size budget")
    return result


def sections(text):
    return [s.strip() for s in re.split(r"(?m)(?=^## )", text)[1:]]


def select(question):
    """Always supply the foundation, then a few matching complete sections."""
    docs = documents()
    foundation = sections(docs[FILES[0]])[0]
    selected = [(FILES[0], foundation)]
    t = topic(question)
    names = {
        "market_calendar": ["market-basics.md", "dashboard-and-data.md"],
        "data_dates": [
            "market-basics.md",
            "dashboard-and-data.md",
            "common-questions.md",
        ],
        "funds": ["funds-and-teams.md", "silverfund-overview.md"],
        "research": ["investment-research.md"],
        "metrics": ["dashboard-and-data.md", "market-basics.md"],
        "website": ["dashboard-and-data.md"],
    }.get(t, ["market-basics.md", "funds-and-teams.md", "dashboard-and-data.md"])
    words = set(re.findall(r"[a-z]{3,}", question.lower())) - {
        "what",
        "does",
        "that",
        "this",
        "with",
        "about",
        "fund",
        "general",
        "explain",
        "knowledge",
    }
    candidates = []
    for name in names:
        for index, section in enumerate(sections(docs[name])):
            if (name, section) in selected:
                continue
            heading = section.splitlines()[0].lower()
            score = sum(3 if w in heading else 1 for w in words if w in section.lower())
            if t in {"data_dates", "market_calendar"} and re.search(
                r"friday|earlier date|requested dates|stale|trading days|hours", heading
            ):
                score += 4
            candidates.append((score, -index, name, section))
    # A broad fallback uses overview sections, not the entire corpus.
    candidates.sort(key=lambda x: (-x[0], names.index(x[2]), -x[1]))
    for _, _, name, section in candidates:
        trial = selected + [(name, section)]
        if (
            len(trial) <= 5
            and sum(len(s) + len(n) + 100 for n, s in trial) <= MAX_CONTEXT_CHARS
        ):
            selected = trial
    version = sha256("".join(docs.values()).encode()).hexdigest()
    return [
        {
            "id": f"K{i}",
            "documentKey": name,
            "section": s.splitlines()[0].removeprefix("## "),
            "excerpt": s,
            "version": version,
            "kind": "general_knowledge",
        }
        for i, (name, s) in enumerate(selected, 1)
    ]


def blocks(selected):
    return [
        f"[{s['id']}] General knowledge: {s['documentKey']} / {s['section']}\n{s['excerpt']}"
        for s in selected
    ]


def record_hint(result, tool_name=None):
    """Capture only bounded metadata from successful structured tool results."""
    state = CAPTURE.get()
    if state is None or not isinstance(result, dict):
        return
    mapping = {
        "get_latest_fund_value": "portfolio value",
        "get_portfolio_summary": "portfolio value",
        "get_top_positions": "positions",
        "get_all_holdings_summary": "holdings",
        "get_holding_summary": "return",
        "get_latest_dividends": "dividends",
        "get_dividends": "dividends",
        "compare_fund_values": "portfolio value",
    }
    if tool_name in mapping and not state["hint"].get("metric"):
        state["hint"]["metric"] = mapping[tool_name]
    from datetime import date

    for field, target in (("start", "start_date"), ("end", "end_date")):
        try:
            state["hint"][target] = date.fromisoformat(str(result[field])).isoformat()
        except (KeyError, ValueError):
            pass
    for field in ("as_of_date", "date", "end", "as_of"):
        value = result.get(field)
        if value is not None:
            try:
                state["hint"]["as_of"] = date.fromisoformat(str(value)).isoformat()
                break
            except ValueError:
                continue


def response_style(question):
    # Context resolution adds explanatory instructions, not a request for detail.
    question = question.removeprefix("Explain data dates and freshness. ").split(
        "\nUnverified reference hints", 1
    )[0]
    detailed = bool(
        re.search(
            r"\b(?:detail(?:ed|s)?|in depth|analysis|compare|comparison|explain|formula|equation|calculate|compute|step.by.step)\b",
            question,
            re.I,
        )
    )
    return (
        "Answer the question directly first. "
        + (
            "The user requests explanation, analysis or detail: give the necessary depth, without repetition. "
            if detailed
            else "For a routine question, use approximately 1–3 sentences, without headings or lists unless needed to enumerate requested records. "
        )
        + "Preserve essential caveats and citations; never truncate evidence or financial qualifications to meet a length target. "
        "When using Markdown, put headings on their own lines and keep paragraphs and list blocks separate. "
        "A generic freshness question needs only a short conditional explanation, not a multi-section essay. "
        "Client reference dates are unverified: call them previously displayed dates, never verified latest records. "
        "Do not diagnose processing delays or claim current data without a corresponding source check."
    )


def calendar_dates(question):
    """Parse complete explicit dates without inventing missing years."""
    from datetime import date, datetime

    dates = set()
    for value in re.findall(r"\b\d{4}-\d{2}-\d{2}\b", question):
        try:
            dates.add(date.fromisoformat(value))
        except ValueError:
            pass
    for value in re.findall(
        r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d{1,2},? \d{4}\b",
        question,
        re.I,
    ):
        for fmt in ("%B %d %Y", "%b %d %Y"):
            try:
                dates.add(datetime.strptime(value.replace(",", "").title(), fmt).date())
                break
            except ValueError:
                pass
    return dates


def calendar_facts(question):
    """Calendar weekday arithmetic is separate from recorded trading sessions."""
    dates = calendar_dates(question)
    facts = "; ".join(
        f"{day.isoformat()} is {day.strftime('%A')}" for day in sorted(dates)
    )
    return (
        "Computed calendar facts (not trading-session, database-freshness or processing evidence): "
        + (facts + ". " if facts else "No unambiguous complete date was supplied. ")
        + "Only state weekdays from these computed facts; do not invent dated examples or infer a year. A weekday does not prove a trading session or explain a delay."
    )
