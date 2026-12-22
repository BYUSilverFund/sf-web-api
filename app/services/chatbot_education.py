"""Reviewed educational definitions, never measured fund values or document facts."""

import re


# MSCI IndexMetrics, Appendix A, Tracking Error (p.27): annualized standard
# deviation of active returns. The displayed sample estimator makes n-1 explicit.
TRACKING_ERROR_SOURCE = (
    "https://www.msci.com/documents/1296102/1336482/Introducing_MSCI_IndexMetrics.pdf/"
    "23cbc36f-cf2c-4bf0-96c3-206eecdfdf6d#page=27"
)
TRACKING_ERROR_ANSWER = (
    "**General finance definition:** tracking error is the standard deviation "
    "of a portfolio's active returns relative to its benchmark.\n\n"
    r"\[a_t = R_{p,t} - R_{b,t},\qquad \bar a = \frac{1}{n}\sum_{t=1}^{n}a_t\]"
    "\n\nUsing the sample standard deviation:\n\n"
    r"\[\mathrm{TE}_{\mathrm{periodic}} = \sqrt{\frac{1}{n-1}\sum_{t=1}^{n}(a_t-\bar a)^2}\]"
    "\n\n"
    r"Here \(R_{p,t}\) is the portfolio return, \(R_{b,t}\) is the benchmark return, "
    r"and \(n\geq2\) is the number of matched return periods. "
    "Use the same dates, frequency and units for both series.\n\n"
    "Under the usual square-root-of-time annualization assumption:\n\n"
    r"\[\mathrm{TE}_{\mathrm{annual}} = \mathrm{TE}_{\mathrm{periodic}}\sqrt{m}\]"
    "\n\n"
    r"\(m\) is periods per year: 12 for monthly data, or conventionally 252 for "
    "daily trading returns. A single portfolio-minus-benchmark return is active "
    "return, not this volatility measure.\n\n"
    "This explains the formula; it does not calculate a Silver Fund metric or "
    "claim that a fund document contains it. "
    f"[MSCI IndexMetrics, Appendix A]({TRACKING_ERROR_SOURCE})"
)


def general_finance_answer(question: str) -> str | None:
    """Full-match educational intent only; fund/manual/calculation requests stay scoped."""
    normalized = " ".join(question.lower().split()).strip(" ?.!")
    for typo, corrected in {
        "trackign": "tracking",
        "trackin": "tracking",
        "formual": "formula",
        "fomula": "formula",
    }.items():
        normalized = re.sub(r"\b" + typo + r"\b", corrected, normalized)
    concept = r"(?:the )?tracking error(?: (?:formula|equation|definition))?"
    if re.fullmatch(
        rf"(?:{concept}|(?:what is|what's|define|explain|show|show me|give me) {concept}"
        r"|(?:what is|show me|give me) (?:the )?(?:formula|equation) for tracking error"
        r"|how (?:do (?:i|you)|to) (?:calculate|compute) tracking error)",
        normalized,
    ):
        if re.search(r"formula|equation|calculat|comput|explain|detail", normalized):
            return TRACKING_ERROR_ANSWER
        return (
            "**General finance definition:** tracking error measures the variability of a portfolio’s returns relative to its benchmark. "
            "It is not a single period’s active return or a measured Silver Fund result. "
            f"[MSCI IndexMetrics, Appendix A]({TRACKING_ERROR_SOURCE})"
        )
    return None
