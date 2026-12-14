"""Conservative research answers from literal evidence, independent of model wording.

No model, portfolio database, financial calculation or guessed latest target lives
here. Unsupported/ambiguous targets stay unattributed or cause abstention.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
import json
import re


TARGET_QUESTION = re.compile(r"\b(?:target\s+prices?|price\s+targets?)\b", re.I)
RESEARCH_QUESTION = re.compile(
    r"\b(?:thes(?:is|es)|research|documents?|presentations?|excerpts?|valuation|forecasts?|revenue|earnings|investment\s+case)\b",
    re.I,
)
NO_RESEARCH = (
    "The retrieved research does not provide enough evidence to answer this question. "
    "I cannot infer a target price or whether the fund holds this company from missing research."
)
HORIZON = (
    r"(?P<horizon>(?:\d+|one|two|three|five|twelve)[ -]*(?:years?|yrs?|y|months?|mos?))"
)
TARGET = re.compile(
    rf"(?<![A-Za-z])(?:{HORIZON}\s+)?(?:target\s*price|price\s*target)"
    r"\s*(?:\([^\n)]{1,40}\))?\s*(?::|=|of|is|at)?\s*"
    r"(?P<currency>US\$|USD\s*\$?|\$)\s*(?P<amount>\d+(?:,\d{3})*(?:\.\d+)?)"
    r"(?!\d|\.\d)",
    re.I,
)
HEADINGS = {
    "street": "Street / consensus",
    "wall street": "Street / consensus",
    "consensus": "Street / consensus",
    "differentiated view": "Analyst / fund view",
    "our view": "Analyst / fund view",
    "fund view": "Analyst / fund view",
    "bull case": "Valuation scenario",
    "base case": "Valuation scenario",
    "bear case": "Valuation scenario",
    "historical targets": "Historical estimate",
}


@dataclass(frozen=True)
class TargetClaim:
    amount: str
    company: str
    currency: str
    horizon: str
    role: str
    date: str
    citation: int
    source: str
    reference: str
    supporting_text: str
    author: str
    scenario: str = "Not supplied"


def _content(value):
    if isinstance(value, dict):
        return "\n".join(
            _content(value[k]) for k in ("title", "text", "notes", "rows") if k in value
        )
    if isinstance(value, list):
        return "\n".join(_content(v) for v in value)
    return str(value) if value is not None else ""


def evidence_text(excerpt):
    """Decode saved Office units; their JSON keys are not research assertions."""
    if not isinstance(excerpt, str):
        return ""
    result = []
    for block in excerpt.splitlines():
        try:
            unit = json.loads(block)
        except (ValueError, TypeError):
            result.append(block)
        else:
            result.append(_content(unit))
    return "\n".join(result)


def source_reference(source):
    ref = source.get("reference") or {}
    if not isinstance(ref, dict):
        ref = {}
    if ref.get("worksheet"):
        cells = ref.get("cells")
        suffix = (
            ", cells " + ", ".join(cells[:12])
            if isinstance(cells, list) and all(isinstance(c, str) for c in cells)
            else (f", row {ref['row']}" if ref.get("row") else "")
        )
        return f"worksheet {ref['worksheet']}" + suffix
    for key in ("slide", "block", "page"):
        if type(ref.get(key)) is int:
            return f"{key} {ref[key]}"
    if source.get("pageReferenceType") == "slide":
        return f"slide {source['page']}"
    return f"page {source.get('page', '?')}"


def _document_date(source):
    # A file date is labeled as such; never use ingestion/modified timestamps as
    # the date of an analyst's valuation or choose the newest value automatically.
    for key in ("researchDate", "documentDate", "document_date"):
        value = source.get(key)
        if isinstance(value, str):
            try:
                return datetime.strptime(value, "%Y-%m-%d").date().isoformat()
            except ValueError:
                pass
    name = source.get("filename") or source.get("documentKey", "")
    pattern = r"(?<![A-Za-z])(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},?\s+\d{4}\b"
    match = re.search(pattern, name, re.I)
    if match:
        try:
            return (
                datetime.strptime(match[0].replace(",", ""), "%B %d %Y")
                .date()
                .isoformat()
                + " (filename)"
            )
        except ValueError:
            pass
    return "Not supplied"


def _horizon(raw):
    if not raw:
        return "Not supplied"
    raw = raw.lower().strip()
    for word, number in {
        "one": "1",
        "two": "2",
        "three": "3",
        "five": "5",
        "twelve": "12",
    }.items():
        raw = re.sub(r"\b" + word + r"\b", number, raw)
    number = re.match(r"\d+", raw)[0]
    return f"{number}-month" if re.search(r"mo", raw) else f"{number}-year"


def literal_target_cells(source):
    """Only complete price assertions in cited literal cells, never formula caches.

    Do not join neighboring labels/numbers: row/column semantics require review.
    """
    ref = source.get("reference") or {}
    result = []
    if not isinstance(ref, dict) or not isinstance(
        source.get("cellEvidence", []), list
    ):
        return result
    for cell in source.get("cellEvidence", []):
        if not isinstance(cell, dict):
            continue
        value = cell.get("value")
        address = cell.get("cell", "")
        if (
            cell.get("kind") != "literal"
            or not isinstance(value, str)
            or value.startswith("=")
            or len(value) > 2000
            or cell.get("sheet") != ref.get("worksheet")
            or not isinstance(address, str)
            or not re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]*", address)
        ):
            continue

        def position(a):
            m = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]*)", a)
            if not m:
                return None
            col = 0
            for letter in m[1]:
                col = col * 26 + ord(letter) - 64
            return col, int(m[2])

        point = position(address)
        cited = False
        for area in ref.get("cells", []):
            if not isinstance(area, str):
                continue
            bounds = area.split(":")
            lo, hi = position(bounds[0]), position(bounds[-1])
            if lo and hi and lo[0] <= point[0] <= hi[0] and lo[1] <= point[1] <= hi[1]:
                cited = True
        if cited and TARGET.search(value):
            result.append((value, address))
    return result


def target_claims(sources, *, company_hint=None):
    claims = []
    for source in sources:
        if type(source.get("citation")) is not int or source["citation"] < 1:
            continue
        kind = (
            source.get("file_type")
            or source.get("documentKey", "").rsplit(".", 1)[-1].lower()
        )
        kind = str(kind).lower().lstrip(".")
        reference = source.get("reference") or {}
        worksheet = kind in {"xlsx", "xlsm", "xls"} or (
            isinstance(reference, dict) and reference.get("worksheet")
        )
        cells = literal_target_cells(source) if worksheet else []
        if worksheet and not cells:
            continue
        tickers = {
            item.get("ticker", "").upper()
            for item in source.get("companyEvidence", [])
            if isinstance(item, dict) and isinstance(item.get("ticker"), str)
        }
        ticker = source.get("ticker")
        if isinstance(ticker, str) and ticker.strip():
            tickers = {ticker.split()[0].upper()}
        tickers.update(
            s.get("company", "")
            for s in source.get("primarySubjects", [])
            if isinstance(s, dict) and isinstance(s.get("company"), str)
        )
        company = ", ".join(sorted(tickers - {""})) or company_hint or "Not established"
        ambiguous_company = len(tickers - {""}) > 1
        text = (
            "\n".join(value for value, _ in cells)
            if worksheet
            else evidence_text(source.get("excerpt", ""))
        )
        role = "Research target; author not established"
        scenario = "Not supplied"
        for line in text.splitlines():
            plain = re.sub(r"[*_#]", "", line).strip().rstrip(":")
            heading = HEADINGS.get(plain.lower())
            if heading:
                role = heading
                scenario = (
                    plain.lower().split()[0]
                    if plain.lower() in {"bull case", "base case", "bear case"}
                    else "Not supplied"
                )
                continue
            for match in TARGET.finditer(plain):
                if ambiguous_company:
                    # A sector report's primary subjects do not all own every
                    # target. Require a single explicit company on this line.
                    named = {
                        t
                        for t in tickers
                        if re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", plain, re.I)
                    }
                    if len(named) != 1 or company_hint and company_hint not in named:
                        continue
                    company = next(iter(named))
                suffix_text = plain[match.end() :]
                if (
                    suffix_text[:1].isalpha()
                    or suffix_text.startswith("%")
                    or re.match(
                        r"\s*(?:million|billion|trillion|thousand|cents|pence|mn|bn|[mkb])\b",
                        suffix_text,
                        re.I,
                    )
                    or re.match(
                        r"\s*(?:or|to|through|[-–—])\s*\$?\d", suffix_text, re.I
                    )
                    or re.search(
                        r"\b(?:revised|raised|lowered|updated|changed)\s+to\s*\$",
                        suffix_text,
                        re.I,
                    )
                ):
                    # Preserve units/alternatives by abstaining on formats that the
                    # literal-price grammar cannot faithfully represent.
                    continue
                prefix = plain[max(0, match.start() - 180) : match.start()]
                local_role = role
                clause = re.split(r"[.!?;]|\bbut\b|\bhowever\b", prefix, flags=re.I)[-1]
                if prefix.rstrip().lower().endswith("non-") or re.search(
                    r"\b(?:no|not|never|without)\b", clause, re.I
                ):
                    continue  # A negated or rejected target is not a target assertion.
                if re.search(r"\b(?:historical|previous|prior|old)\b", prefix, re.I):
                    local_role = "Historical estimate"
                elif re.search(
                    r"\b(?:bull|bear|base)\s+case\b|\b(?:scenario|illustrative|hypothetical|example)\b|using (?:a |the )?(?:P/E|PE|EV/EBITDA)|using [^.;]{0,70}multiple|(?:P/E|PE|EV/EBITDA) (?:method|analysis)",
                    clause + re.split(r"[.!?;]", suffix_text, maxsplit=1)[0],
                    re.I,
                ):
                    local_role = "Valuation scenario"
                elif re.search(r"\bstreet\b|\bconsensus\b", prefix, re.I):
                    local_role = "Street / consensus"
                elif re.search(r"\b(?:we|our|I)\b", prefix, re.I):
                    local_role = "Document author’s target"
                horizon = _horizon(match["horizon"])
                scenario_match = re.search(
                    r"\b(bull|base|bear)\s+case\b",
                    clause + re.split(r"[.!?;]", suffix_text, maxsplit=1)[0],
                    re.I,
                )
                claim_scenario = (
                    scenario_match[1].lower() if scenario_match else scenario
                )
                authority = source.get("researchAuthority")
                if local_role in {
                    "Research target; author not established",
                    "Document author’s target",
                    "Analyst / fund view",
                }:
                    if authority == "external":
                        local_role = "Third-party target"
                    elif (
                        authority == "internal"
                        and local_role != "Research target; author not established"
                    ):
                        local_role = "Silver Fund research target"
                if horizon == "Not supplied":
                    labeled = re.search(
                        r"\((\d+[ -]*(?:years?|yrs?|y|months?|mos?))\)", match[0], re.I
                    )
                    if labeled:
                        horizon = _horizon(labeled[1])
                if horizon == "Not supplied":
                    suffix = re.search(
                        r"\((\d+)[ -]*(years?|months?)\)", plain[match.end() :]
                    )
                    if suffix:
                        horizon = _horizon(suffix[0].strip("()"))
                claims.append(
                    TargetClaim(
                        amount=str(Decimal(match["amount"].replace(",", ""))),
                        company=company,
                        currency="USD"
                        if match["currency"].upper().startswith(("US$", "USD"))
                        else "$; currency not stated",
                        horizon=horizon,
                        role=local_role,
                        date=_document_date(source),
                        citation=source["citation"],
                        source=source.get("filename")
                        or source.get("documentKey", "Unknown document"),
                        reference=(
                            f"worksheet {reference['worksheet']}, cell "
                            + next(
                                address
                                for value, address in cells
                                if plain in re.sub(r"[*_#]", "", value)
                            )
                            if worksheet
                            else source_reference(source)
                        ),
                        supporting_text=plain,
                        author=str(
                            source.get("author")
                            or source.get("authors")
                            or "Not supplied"
                        ),
                        scenario=claim_scenario,
                    )
                )
    return list(dict.fromkeys(claims))


def _cell(value):
    return str(value).replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def _target_role_group(role):
    # Unknown authorship and first-person attribution can support the same target;
    # retain each attribution in the rendered row rather than repeat the price.
    if role in {"Research target; author not established", "Document author’s target"}:
        return "Research target"
    return role


def target_answer(sources, *, company_hint=None):
    claims = target_claims(sources, company_hint=company_hint)
    if not claims:
        return (
            "The retrieved research does not establish a literal target price with supporting evidence. "
            "No target price can be verified from these excerpts. Spreadsheet formulas are not verified financial results."
        )
    grouped = defaultdict(set)
    for c in claims:
        grouped[
            (c.company, _target_role_group(c.role), c.horizon, c.currency, c.scenario)
        ].add(Decimal(c.amount))
    conflict = any(len(values) > 1 for values in grouped.values())
    parts = [
        "The retrieved research contains potentially conflicting target values for the same company, role and horizon. "
        "They may reflect revisions or differing assumptions; no single target is selected."
        if conflict
        else "The retrieved research states the following target values."
    ]
    parts.extend(
        [
            "",
            "| Company | Target | Role | Horizon | Scenario | Document date | Source |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    rows = {}
    for claim in claims:
        key = (
            claim.company,
            Decimal(claim.amount),
            claim.currency,
            _target_role_group(claim.role),
            claim.horizon,
            claim.scenario,
        )
        rows.setdefault(key, []).append(claim)
    for group in rows.values():
        c = group[0]
        evidence = list(
            dict.fromkeys(
                f"{item.source}, {item.reference} [{item.citation}] ({item.date}; author: {item.author})"
                for item in group
            )
        )
        dates = "; ".join(dict.fromkeys(item.date for item in group))
        parts.append(
            "| "
            + " | ".join(
                _cell(value)
                for value in (
                    c.company,
                    f"{c.amount} ({c.currency})",
                    "; ".join(dict.fromkeys(item.role for item in group)),
                    c.horizon,
                    c.scenario,
                    dates,
                    "; ".join(evidence),
                )
            )
            + " |"
        )
    parts.extend(
        [
            "",
            "Dates and attribution are limited to the supplied evidence. These are research statements, not verified current prices or a recommendation.",
        ]
    )
    if any(s.get("targetSearchLimited") or s.get("truncated") for s in sources):
        parts.append(
            "Some target evidence was omitted by retrieval or context limits; additional targets may exist."
        )
    return "\n".join(parts)


def requested_tickers(question):
    requested = {
        a or b
        for a, b in re.findall(
            r"\$([A-Za-z][A-Za-z0-9.-]{0,19})|\b([A-Z]{2,10})\b", question
        )
    }
    requested = {t.upper() for t in requested} - {
        "IT",
        "TSR",
        "PDF",
        "PPTX",
        "XLSX",
        "USD",
        "DCF",
        "WACC",
        "EBITDA",
        "IRR",
        "PE",
        "WHAT",
        "IS",
        "THE",
        "OUR",
        "FOR",
        "PRICE",
        "TARGET",
        "AND",
        "FUND",
    }
    for match in re.finditer(
        r"(?:\b(?:for|of)\s+([A-Za-z][A-Za-z0-9.-]{1,19})\s*[?.]?\s*$)|(?:\b([A-Za-z][A-Za-z0-9.-]{1,19})['’]s?\s+(?:target\s+prices?|price\s+targets?))",
        question,
        re.I,
    ):
        requested.add(next(v for v in match.groups() if v).upper())
    return requested - {"OUR", "THE", "MY", "ITS", "YEAR", "YEARS"}


def research_subjects(question, sources):
    """Resolve names from retrieved, reviewed identities rather than a ticker list."""
    found = set()
    for source in sources:
        for subject in source.get("primarySubjects", []):
            if not isinstance(subject, dict) or not isinstance(
                subject.get("company"), str
            ):
                continue
            aliases = [
                subject["company"],
                subject.get("name", ""),
                *subject.get("matched_aliases", []),
            ]
            if any(
                isinstance(alias, str)
                and alias
                and re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", question, re.I)
                for alias in aliases
            ):
                found.add(subject["company"].upper())
    return sorted(found)[:8]


def research_sources(question, sources):
    """Keep explicit ticker attribution; an incidental peer mention is insufficient."""
    requested = requested_tickers(question)
    identified = research_subjects(question, sources)
    if identified:
        # A name's last word can resemble a ticker to the legacy grammar. Replace
        # only tokens of a fully matched reviewed alias, never an explicit $ticker.
        for source in sources:
            for subject in source.get("primarySubjects", []):
                if (
                    not isinstance(subject, dict)
                    or subject.get("company") not in identified
                ):
                    continue
                for alias in [
                    subject.get("name", ""),
                    *subject.get("matched_aliases", []),
                ]:
                    if (
                        isinstance(alias, str)
                        and alias
                        and re.search(
                            r"(?<!\w)" + re.escape(alias) + r"(?!\w)", question, re.I
                        )
                    ):
                        requested -= {
                            word.upper()
                            for word in alias.split()
                            if not re.search(
                                r"\$" + re.escape(word) + r"\b", question, re.I
                            )
                        }
        requested.update(identified)
    if not requested:
        return sources
    selected = []
    for source in sources:
        tickers = set()
        value = source.get("ticker")
        if isinstance(value, str) and value.strip():
            tickers.add(value.split()[0].upper().lstrip("$"))
        for item in source.get("primarySubjects", []):
            if isinstance(item, dict) and isinstance(item.get("company"), str):
                tickers.add(item["company"].upper())
        for item in source.get("companyEvidence", []):
            if isinstance(item, dict) and isinstance(item.get("ticker"), str):
                tickers.add(item["ticker"].upper())
        metadata = source.get("company_metadata") or {}
        if isinstance(metadata, dict):
            tickers.update(
                t.upper() for t in metadata.get("tickers", []) if isinstance(t, str)
            )
        # An explicit primary identity takes precedence over mentions of peers.
        if tickers:
            if requested & tickers:
                selected.append(source)
        elif any(
            re.search(
                r"(?<![A-Za-z0-9])" + re.escape(t) + r"(?![A-Za-z0-9])",
                source.get("filename") or source.get("documentKey", ""),
                re.I,
            )
            for t in requested
        ):
            selected.append(source)
    return selected


def is_research_question(question):
    # Actual investment recommendations require scoped research. Educational
    # definitions are routed separately and never enter this evidence guard.
    if re.search(
        r"\bshould\b.{0,60}\b(?:buy|sell|hold|invest)\b|"
        r"\b(?:recommend|recommendation)\b.{0,60}\b(?:for|buy|sell|hold|invest)\b",
        question,
        re.I,
    ):
        return True
    if (
        thesis_question(question)
        or model_discovery(question)
        or TARGET_QUESTION.search(question)
        or re.search(r"\bthes(?:is|es)\b", question, re.I)
    ):
        return True
    if re.search(
        r"\b(?:holdings?|cost basis|trades?|dividends?|portfolio|positions?|fund value)\b",
        question,
        re.I,
    ):
        return False
    return bool(RESEARCH_QUESTION.search(question))


def research_answer(question, sources):
    """Return a guarded answer, or None for the existing general/tool runtime."""
    if not is_research_question(question):
        return None
    sources = research_sources(question, sources)
    if TARGET_QUESTION.search(question):
        requested = requested_tickers(question)
        response = target_answer(
            sources, company_hint=next(iter(requested)) if len(requested) == 1 else None
        )
        if re.search(r"\bour\b|(?:silver fund|fund)['’]s?", question, re.I) and not any(
            c.role == "Silver Fund research target" for c in target_claims(sources)
        ):
            response += "\n\nSilver Fund ownership of a target is not established by these excerpts. A document author's estimate or an outside analyst target is not automatically the fund's own target."
        return response
    if model_discovery(question):
        return discovery_answer(sources)
    if not any(evidence_text(s.get("excerpt", "")).strip() for s in sources):
        return NO_RESEARCH
    if thesis_question(question):
        return thesis_answer(question, sources)
    return None


def thesis_question(question):
    if purchase_question(question) or re.search(
        r"thes(?:is|es)|investment case|investment rationale", question, re.I
    ):
        return True
    if re.match(r"^\s*why\b", question, re.I):
        from app.services.chatbot_context import subjects

        return bool(subjects(question))
    return False


def purchase_question(question):
    return bool(
        re.search(
            r"\bwhy\b.*\b(?:buy|bought|purchased|invested|initiated)\b|\b(?:basis|rationale|reason)\b.*\b(?:purchase|investment decision)\b",
            question,
            re.I,
        )
    )


def model_discovery(question):
    return bool(
        re.search(r"\b(?:find|locate|show|open|download|where|which)\b", question, re.I)
        and re.search(r"valuation\s+model|workbook|spreadsheet", question, re.I)
    )


def discovery_answer(sources):
    files = {}
    for source in sources:
        kind = (
            source.get("file_type")
            or source.get("documentKey", "").rsplit(".", 1)[-1].lower()
        )
        if kind in {"xlsx", "xlsm", "xls"}:
            files.setdefault(source["documentKey"], []).append(source)
    if not files:
        return "No matching valuation workbook was retrieved in the selected fund."
    lines = ["Found these valuation workbooks:", ""]
    for group in files.values():
        source = group[0]
        sections = list(
            dict.fromkeys(
                section
                for item in group
                for section in (
                    item.get("modelSections")
                    or (
                        [item["reference"]["worksheet"]]
                        if (item.get("reference") or {}).get("worksheet")
                        else []
                    )
                )
            )
        )
        lines.append(
            f"- **{source.get('filename') or source['documentKey']}**"
            + (f" — {', '.join(sections)}" if sections else "")
            + " "
            + " ".join(f"[{item['citation']}]" for item in group)
            + f" — original reference: `{source['documentKey']}`"
        )
    if any(item.get("documentId") for group in files.values() for item in group):
        lines.extend(
            ["", "Download the original workbook using the file controls below."]
        )
    return "\n".join(lines)


def _first_sentence(text):
    sentence = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text.strip())[0]
    return sentence if len(sentence) <= 350 else ""


def _thesis_points(sources):
    # Prefer explicit numbered thesis outlines over inferring points from prose.
    for source in sources:
        text = evidence_text(source.get("excerpt", ""))
        if not re.search(r"thesis|theses|investment case", text, re.I):
            continue
        outline = []
        for line in text.splitlines():
            line = line.strip()
            if re.search(
                r"\b(?:we|fund)\b.*\b(?:bought|purchased|invested|initiated|sold)\b",
                line,
                re.I,
            ):
                continue
            point = re.match(r"Point\s+\d+\s*:\s*(.+)", line, re.I)
            if point:
                outline.append([point[1], []])
            elif outline and line and len(line) <= 80:
                outline[-1][1].append(line)
        if outline:
            return [
                (
                    point + (" — " + "; ".join(details[:3]) if details else ""),
                    [source["citation"]],
                )
                for point, details in outline[:4]
            ]
    points = []
    seen = set()
    for source in sources:
        text = evidence_text(source.get("excerpt", ""))
        if not re.search(r"thesis|theses|investment case", text, re.I):
            continue
        headings = []
        for line in text.splitlines():
            line = line.strip()
            if not line or re.search(r"thesis|theses|investment case", line, re.I):
                continue
            if len(line) < 75 and not re.search(r"[.!?]$", line):
                headings = (headings + [line])[-2:]
                continue
            if re.search(r"target price|price target", line, re.I):
                continue
            if re.search(
                r"\b(?:we|fund)\b.*\b(?:bought|purchased|invested|initiated|sold)\b",
                line,
                re.I,
            ):
                continue
            sentence = _first_sentence(line)
            if not sentence or len(sentence) < 45:
                continue
            heading = " — ".join(headings)
            key = re.sub(r"\W", "", heading or sentence).lower()
            if key in seen:
                continue
            seen.add(key)
            points.append(
                (
                    (f"**{heading}:** " if heading else "") + sentence,
                    [source["citation"]],
                )
            )
            if len(points) == 3:
                return points
    return points


def requires_internal_thesis(question):
    return bool(
        re.search(
            r"(?:silver fund|fund)['’]s?\s+(?:own\s+)?(?:investment\s+)?thesis|\bour\s+(?:own\s+)?(?:investment\s+)?thesis",
            question,
            re.I,
        )
    )


def thesis_sources(question, sources):
    own = requires_internal_thesis(question)
    return [
        s
        for s in sources
        if (not purchase_question(question) or s.get("researchAuthority") != "external")
        and (not own or s.get("researchAuthority") == "internal")
    ]


def thesis_answer(question, sources):
    from app.services.chatbot_context import subjects

    company = research_subjects(question, sources) or subjects(question)
    sources = thesis_sources(question, sources)
    label = " / ".join(company) if company else "the company"
    purchase = purchase_question(question)
    decisions = []
    if purchase:
        for source in sources:
            for line in evidence_text(source.get("excerpt", "")).splitlines():
                for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])", line):
                    if len(sentence) > 500 or not set(company).intersection(
                        subjects(sentence)
                    ):
                        continue
                    purchase_statement = re.search(
                        r"\b(the [A-Za-z ]{1,45}fund)\s+(?:bought|purchased|invested in|initiated a position in)\s+(.+?)\s+(?:because|based on|due to|on the basis of)\b",
                        sentence,
                        re.I,
                    )
                    if not purchase_statement or re.search(
                        r"\b(?:not|never|false|hypothetical|example|would|if)\b",
                        sentence,
                        re.I,
                    ):
                        continue
                    from app.funds import normalize_fund

                    try:
                        actor = normalize_fund(
                            purchase_statement[1].lower().removeprefix("the ")
                        )
                    except ValueError:
                        continue
                    if (
                        actor
                        and (
                            not source.get("fund")
                            or normalize_fund(source["fund"]) == actor
                        )
                        and set(subjects(purchase_statement[2])) == set(company)
                    ):
                        decisions.append(f"“{sentence.strip()}” [{source['citation']}]")
    points = _thesis_points(sources)
    if not points and not decisions:
        return "The retrieved excerpts do not contain enough explicit investment-thesis evidence to answer. Please provide the thesis section or additional research."
    lines = []
    if purchase:
        lines.append(
            "The source explicitly links a purchase to its rationale: "
            + " ".join(decisions[:2])
            if decisions
            else "The retrieved excerpts do not establish that this thesis was the basis for an actual fund purchase."
        )
        lines.append("")
    if points:
        external = any(s.get("researchAuthority") == "external" for s in sources)
        if external:
            lines.append(
                "The cited excerpts include third-party opinions; they do not establish Silver Fund's own thesis or investment decision."
            )
        lines.extend([f"The investment thesis for {label} was:", ""])
        lines.extend(
            "- " + point + " " + "".join(f"[{citation}]" for citation in citations)
            for point, citations in points
        )
    return "\n".join(lines)


def asserts_fund_purchase(answer):
    for sentence in re.split(r"(?<=[.!?])\s+", answer):
        if re.search(
            r"\b(?:not|never|cannot|no evidence|doesn't|don't)\b", sentence, re.I
        ):
            continue
        if re.search(
            r"\b(?:we|the fund|our fund|(?:the )?(?:Grad|Graduate|Quant|Undergrad|Brigham Capital) Fund)\b.{0,80}\b(?:bought|purchased|invested|initiated|purchase|investment decision)\b",
            sentence,
            re.I,
        ):
            return True
    return False
