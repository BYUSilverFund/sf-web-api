"""Pure bounded candidate selection; mirrored in sf-web-api with a parity test."""

import re

STOP = set(
    "the a an and or in of is are what which can from be to with does its our according available verified extracted cells workbook inputs assumptions".split()
)
FACETS = [
    (
        r"revenue|forecast|operating|growth|assumption",
        r"forecast|operating|drivers|income",
    ),
    (r"valuation|dcf|discount|wacc|terminal|assumption|inputs", r"dcf|wacc"),
    (r"workbook|model|spreadsheet", r"^cover$|^inputs$"),
]


def select(candidates, question, requested, limit=5):
    workbook = bool(re.search(r"workbook|spreadsheet|\bmodel\b", question, re.I))
    query = set(re.findall(r"[a-z]+", question.lower())) - STOP
    for m in candidates:
        words = set(re.findall(r"[a-z]+", m["text"].lower()))
        m["ranking_score"] = m["score"] + (
            0.035 * min(len(query & words), 8) if workbook else 0
        )
    ranked = sorted(
        candidates,
        key=lambda m: (-m["ranking_score"], m["source_id"], m["reference_id"]),
    )
    if ranked and re.search(r"\bsector\s+(?:report|update)\b", question, re.I):
        ranked = [m for m in ranked if m["source_id"] == ranked[0]["source_id"]]
    selected = []
    seen = set()
    if workbook and ranked:
        best = {}
        for m in ranked:
            for subject in m.get("primary_subjects", []):
                if not requested or subject["company"] in requested:
                    best.setdefault(subject["company"], m["source_id"])
        chosen = set(best.values()) if best else {ranked[0]["source_id"]}
        ranked = [m for m in ranked if m["source_id"] in chosen]
        for trigger, pattern in FACETS:
            if not re.search(trigger, question, re.I):
                continue
            for source in sorted(chosen):
                match = next(
                    (
                        m
                        for m in ranked
                        if m["source_id"] == source
                        and any(
                            re.search(pattern, r.get("sheet", ""), re.I)
                            for r in m.get("references", [])
                        )
                        and (m["source_id"], m["reference_id"]) not in seen
                    ),
                    None,
                )
                if match:
                    selected.append(match)
                    seen.add((match["source_id"], match["reference_id"]))
                    if len(selected) == limit:
                        return selected
    for m in ranked:
        key = (m["source_id"], m["reference_id"])
        if key not in seen:
            selected.append(m)
            seen.add(key)
        if len(selected) == limit:
            break
    return selected
