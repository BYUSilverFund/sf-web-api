"""Pure bounded candidate selection; mirrored in sf-web-api with a parity test."""

import math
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


def helper(candidate):
    refs = candidate.get("references", [])
    return bool(refs) and all(r.get("state") in {"hidden", "veryHidden"} for r in refs)


def intent(question):
    if re.search(
        r"thes(?:is|es)|investment case|why.*(?:buy|bought|invest)", question, re.I
    ):
        return "thesis"
    if re.search(r"target\s+price|price\s+target", question, re.I):
        return "target"
    return "general"


def direct(candidate, mode):
    pattern = {
        "thesis": r"thes(?:is|es)|investment case",
        "target": r"target\s+price|price\s+target",
    }.get(mode)
    return bool(pattern and re.search(pattern, candidate["text"], re.I))


def select(candidates, question, requested, limit=5):
    if limit <= 0:
        return []
    # Fail closed on malformed similarity; metadata identities outrank peer mentions.
    candidates = [
        m
        for m in candidates
        if isinstance(m.get("score"), (int, float))
        and math.isfinite(m["score"])
        and (
            not requested
            or not m.get("primary_subjects")
            or requested.intersection(s.get("company") for s in m["primary_subjects"])
        )
    ]
    mode = intent(question)
    workbook = bool(re.search(r"workbook|spreadsheet|\bmodel\b", question, re.I))
    query = set(re.findall(r"[a-z]+", question.lower())) - STOP
    for m in candidates:
        words = set(re.findall(r"[a-z]+", m["text"].lower()))
        m["ranking_score"] = m["score"] + (
            0.035 * min(len(query & words), 8) if workbook else 0
        )
    ranked = sorted(
        candidates,
        key=lambda m: (
            helper(m),
            not direct(m, mode),
            -m["ranking_score"],
            m["source_id"],
            m["reference_id"],
        ),
    )
    if ranked and re.search(r"\bsector\s+(?:report|update)\b", question, re.I):
        ranked = [m for m in ranked if m["source_id"] == ranked[0]["source_id"]]
    if not workbook:
        # Cover distinct source documents within each evidence tier before taking
        # more passages from one document. Conflicting versions stay available.
        ordered = []
        for tier in dict.fromkeys((helper(m), not direct(m, mode)) for m in ranked):
            group = [m for m in ranked if (helper(m), not direct(m, mode)) == tier]
            documents = set()
            first, rest = [], []
            for m in group:
                (rest if m["source_id"] in documents else first).append(m)
                documents.add(m["source_id"])
            ordered.extend(first + rest)
        ranked = ordered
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
    # Exact repeated text must not consume the evidence budget. Preserve the best
    # original reference rather than rewriting or combining financial passages.
    texts = {(m["source_id"], re.sub(r"\s+", " ", m["text"]).strip()) for m in selected}
    for m in ranked:
        key = (m["source_id"], m["reference_id"])
        content = (m["source_id"], re.sub(r"\s+", " ", m["text"]).strip())
        if key not in seen and content not in texts:
            selected.append(m)
            seen.add(key)
            texts.add(content)
        if len(selected) == limit:
            break
    return selected
