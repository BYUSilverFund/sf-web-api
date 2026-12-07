"""Native SQL candidate retrieval and source projection inside the existing runtime."""

import json
import re
from sqlalchemy import text

from app.services.native_selection import select
from app.services.native_selection import helper, intent
from app import research_diagnostics as diagnostics


MAX_CANDIDATES = 400


def contains(value, alias):
    return bool(
        alias and re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", value, re.I)
    )


def retrieve(connection, embedding, fund, fund_aliases, predicate, question):
    """Return native candidates, or None when this scope has only legacy rows.

    Adding empty metadata columns must not switch existing PDF-only scopes away
    from their legacy retrieval (including target-price handling).
    """
    # Company identities are source-reviewed metadata; no path-based ownership inference.
    catalog = list(
        connection.execute(
            text(f"""
                SELECT DISTINCT documents.metadata->'primary_subjects' AS subjects
                FROM chatbot.ingestion_state documents
                JOIN chatbot.embeddings chunks USING(document_key)
                WHERE documents.processing_status='indexed' {predicate}
                  AND chunks.metadata->>'version' = '1'
            """),
            {"fund": fund, "fund_aliases": fund_aliases},
        ).mappings()
    )
    if not catalog:
        return None
    requested = set()
    for row in catalog:
        for subject in row["subjects"] or []:
            aliases = [
                subject.get("company", ""),
                subject.get("name", ""),
                *subject.get("matched_aliases", []),
            ]
            if any(contains(question, a) for a in aliases):
                requested.add(subject["company"])
    workbook = bool(re.search(r"workbook|spreadsheet|\bmodel\b", question, re.I))
    mode = intent(question)
    intent_pattern = {
        "thesis": r"thes(is|es)|investment case",
        "target": r"target[[:space:]]+price|price[[:space:]]+target",
    }.get(mode, r"a^")
    diagnostics.record(
        strategy="native_intent_vector",
        ranking="intent_visibility_vector_dedup",
        intent=intent(question),
        candidate_limit=MAX_CANDIDATES,
        per_section_limit=8,
        company_count=len(requested),
        company_filter=bool(requested),
        workbook_filter=workbook,
    )
    query = text(f"""
       WITH candidates AS (
        SELECT chunks.document_key,chunks.page,chunks.excerpt,
          (to_jsonb(chunks)-'embedding'-'excerpt') || jsonb_build_object('document_metadata',documents.metadata) AS source_metadata,
          chunks.embedding <=> CAST(:embedding AS vector) AS distance,
          chunks.excerpt ~* :intent_pattern AS intent_match,
          row_number() OVER(PARTITION BY chunks.document_key, chunks.metadata->'reference'->>'worksheet'
                            ORDER BY (chunks.excerpt ~* :intent_pattern) DESC,
                                     chunks.embedding <=> CAST(:embedding AS vector),chunks.chunk_number) AS section_rank
        FROM chatbot.embeddings chunks JOIN chatbot.ingestion_state documents USING(document_key)
        WHERE documents.processing_status='indexed' {predicate}
          AND (NOT :workbook OR chunks.metadata->>'file_type' IN ('xlsx','xlsm'))
          AND (NOT :has_companies OR EXISTS (
            SELECT 1 FROM jsonb_array_elements(COALESCE(chunks.metadata->'primary_subjects','[]'::jsonb)) subject
            WHERE subject->>'company'=ANY(:companies)))
       ) SELECT * FROM candidates WHERE section_rank<=8
       ORDER BY intent_match DESC,section_rank,distance,document_key LIMIT :candidate_limit
    """)
    rows = list(
        connection.execute(
            query,
            {
                "embedding": embedding,
                "fund": fund,
                "fund_aliases": fund_aliases,
                "workbook": workbook,
                "has_companies": bool(requested),
                "companies": sorted(requested),
                "candidate_limit": MAX_CANDIDATES,
                "intent_pattern": intent_pattern,
            },
        ).mappings()
    )
    candidates = []
    for row in rows:
        meta = row["source_metadata"].get("metadata") or {}
        candidates.append(
            {
                "source_id": row["document_key"],
                "source_key": row["document_key"],
                "reference_id": str(row["source_metadata"].get("chunk_number", 0)),
                "score": 1 - float(row["distance"]),
                "text": row["excerpt"],
                "references": meta.get("references", []),
                "primary_subjects": meta.get("primary_subjects", []),
                "row": row,
            }
        )
    selected = select(candidates, question, requested, 5)
    scores = [c["score"] for c in selected]
    diagnostics.record(
        candidate_count=len(candidates),
        selected_count=len(selected),
        candidate_limited=len(rows) == MAX_CANDIDATES,
        helper_count=sum(helper(c) for c in candidates),
        duplicate_count=len(candidates)
        - len({re.sub(r"\s+", " ", c["text"]).strip() for c in candidates}),
        **({"score_min": min(scores), "score_max": max(scores)} if scores else {}),
    )
    result = []
    for candidate in selected:
        row = dict(candidate["row"])
        row["candidate_search_limited"] = len(rows) == MAX_CANDIDATES
        result.append(row)
    return result


def valid_reference(reference, kind):
    if not isinstance(reference, dict):
        return False
    if kind == "worksheet":
        cells = reference.get("cells")
        return (
            isinstance(reference.get("worksheet"), str)
            and 0 < len(reference["worksheet"]) <= 200
            and type(reference.get("row")) is int
            and reference["row"] > 0
            and isinstance(cells, list)
            and 0 < len(cells) <= 100
            and all(
                isinstance(c, str)
                and re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]*(?::[A-Z]{1,3}[1-9][0-9]*)?", c)
                for c in cells
            )
        )
    field = {"pdf_page": "page", "slide": "slide", "block": "block"}.get(kind)
    return (
        field is not None
        and type(reference.get(field)) is int
        and 0 < reference[field] <= 2147483647
    )


def project(source, metadata):
    native = metadata.get("metadata")
    if not isinstance(native, dict) or native.get("version") != 1:
        return True
    if not valid_reference(native.get("reference"), native.get("reference_kind")):
        return False
    for name in (
        "filename",
        "file_type",
        "source_path",
        "source_id",
        "content_hash",
        "reference_kind",
    ):
        value = native.get(name)
        if isinstance(value, str) and len(value) <= 2048:
            source[name] = value
    refs = native.get("references", [])
    if isinstance(refs, list) and len(json.dumps(refs)) <= 16000:
        source["nativeReferences"] = refs
    else:
        source["referencesLimited"] = True
    ref = native.get("reference")
    if isinstance(ref, dict) and len(json.dumps(ref)) <= 8000:
        source["reference"] = ref
    subjects = native.get("primary_subjects")
    if isinstance(subjects, list) and len(json.dumps(subjects)) <= 8000:
        source["primarySubjects"] = subjects
    # Preserve the existing ownership and literal/formula distinction through the
    # runtime projection; ingestion already records this evidence without caches.
    if metadata.get("fund") in {
        "grad",
        "undergrad",
        "quant",
        "brigham_capital",
        "quant_paper",
    }:
        source["fund"] = metadata["fund"]
    cells = native.get("cell_evidence")
    if (
        isinstance(cells, list)
        and len(cells) <= 256
        and len(json.dumps(cells)) <= 32000
    ):
        from app.services.chatbot_research import TARGET

        # The excerpt already contains general worksheet evidence. Project only
        # complete literal target assertions here, avoiding duplicate model input.
        targets = [
            c
            for c in cells
            if isinstance(c, dict)
            and c.get("kind") == "literal"
            and isinstance(c.get("value"), str)
            and len(c["value"]) <= 2000
            and TARGET.search(c["value"])
        ]
        source["cellEvidence"] = []
        remaining = 4000
        for cell in targets:
            size = len(json.dumps(cell))
            if size <= remaining:
                source["cellEvidence"].append(cell)
                remaining -= size
        if len(targets) > len(source["cellEvidence"]):
            source["targetSearchLimited"] = True
    document = metadata.get("document_metadata") or {}
    for key in (
        "researchAuthority",
        "researchDate",
        "documentDate",
        "author",
        "documentType",
    ):
        value = document.get(key)
        if isinstance(value, str) and len(value) <= 200:
            source[key] = value
    coverage = (metadata.get("document_metadata") or {}).get("coverage")
    if isinstance(coverage, dict):
        states = {
            name: [
                u.get("number", u.get("name"))
                for u in coverage.get("units", [])
                if u.get("status") == name
            ]
            for name in (
                "blank_extracted_text",
                "blank_extracted_cells",
                "missing_extraction",
                "extraction_failed",
            )
        }
        source["coverageSummary"] = {
            "kind": coverage.get("kind"),
            "unitCount": coverage.get("unit_count"),
            "unitsByStatus": {k: v[:64] for k, v in states.items()},
            "limited": any(len(v) > 64 for v in states.values()),
            "visualCompletenessVerified": False,
        }
    # Office units never become PDF pages; legacy PDF fields remain unchanged.
    if native.get("reference_kind") != "pdf_page":
        source.pop("page", None)
        source.pop("pdfPages", None)
