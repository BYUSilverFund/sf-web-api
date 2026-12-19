"""Current fund totals come from dated portfolio rows, without model generation."""

import re

from app import observability as telemetry
from app.funds import mentioned_funds
from app.services.chatbot_financial import latest_fund_value
from app.services import chatbot_knowledge as knowledge


def is_question(question: str) -> bool:
    # Bounded, intent-local spelling normalization; no fuzzy company/fund matching.
    tokens = {
        "cuurent": "current",
        "curent": "current",
        "currnet": "current",
        "vaule": "value",
        "vlaue": "value",
        "valeu": "value",
    }
    question = re.sub(r"\bwhat['’]s\b", "what is", question.lower())
    question = re.sub(r"\b\w+\b", lambda m: tokens.get(m[0], m[0]), question)
    if re.fullmatch(
        r"\s*what is (?:a |an )?(?:fund|portfolio) (?:value|balance)[?.!]*\s*",
        question,
    ):
        return False
    if re.search(
        r"\b(?:documents?|manuals?|definitions?|define|explain|formulas?|equations?|"
        r"mean(?:s|ing)?|calculate\w*|polic\w*|holdings?|positions?|returns?|profits?|dividends?|thesis|models?|"
        r"compare|comparison|highest|largest|smallest|lowest|rank|changed?|"
        r"historical|was|were|yesterday|last|between|since|students?|educational|"
        r"tracks?|classes|curriculum|teams?|strategy|mandate|purpose|20\d{2})\b",
        question,
    ):
        return False
    return bool(
        (re.search(r"\b(?:funds?|portfolio)\b", question) or mentioned_funds(question))
        and re.search(r"\b(?:values?|worth|assets|size|balance)\b", question)
        and re.search(r"\b(?:current|latest|recent|today|now|is|are)\b", question)
    )


@telemetry.traced("chatbot.tool", "TOOL")
def answer(fund: str) -> tuple[str, str]:
    span = telemetry.current_span()
    span.set_attribute("tool.name", "get_latest_fund_value")
    result = latest_fund_value(fund)
    knowledge.record_hint(result, "get_latest_fund_value")
    span.set_attribute("portfolio.value_status", result["status"])
    label = fund.replace("_", " ").title()
    if result["status"] == "unavailable":
        return (
            f"No recorded portfolio value is available for {label}. I cannot determine its current fund value.",
            "unavailable",
        )
    day = result["as_of_date"].isoformat()
    span.set_attribute("portfolio.as_of_date", day)
    response = (
        f"{label}’s latest reported portfolio value is **{result['value']:,.2f}** "
        f"as of **{day}**, from the portfolio database. "
        "This is the recorded account value, not a return or an individual holding. "
        "The database does not identify the currency, so the amount is shown in stored reporting units."
        + (
            " This record is more than seven days old; it is not a current valuation."
            if result["status"] == "stale"
            else " This is the latest recorded value, not a real-time valuation."
        )
    )
    return response, result["status"]
