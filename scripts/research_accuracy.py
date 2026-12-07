"""Offline synthetic retrieval/evidence benchmark. No models, files written or DB.

Run: python -m scripts.research_accuracy [--baseline-directory DIR]
Synthetic candidate distances are controlled inputs, not embedding-quality claims.
"""

import argparse
import copy
import importlib.util
import json
from pathlib import Path
import sys
from time import perf_counter


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def retrieval_cases():
    for fund in ("grad", "undergrad", "quant", "all_funds"):
        for kind in ("pdf", "pptx", "docx", "xlsx"):
            company = {"pdf": "ZXQ", "pptx": "YTR", "docx": "VNP", "xlsx": "QRS"}[kind]
            question, passage = {
                "pdf": (
                    f"What is the investment thesis for {company}?",
                    "Investment Thesis\nPoint 1: Recurring contracts support growth.",
                ),
                "pptx": (
                    f"What price targets appear in {company} research?",
                    "Base case target price: $81. Historical research estimate.",
                ),
                "docx": (
                    f"What revenue metric does {company} research report?",
                    "Recorded revenue metric: $12 million for the historical reporting period.",
                ),
                "xlsx": (
                    f"What valuation assumptions appear in the {company} workbook?",
                    "Literal valuation assumption: discount rate 0.12; formulas omitted.",
                ),
            }[kind]
            wanted = dict(
                source_id="research",
                reference_id="1",
                score=0.41,
                text=passage,
                file_type=kind,
                primary_subjects=[{"company": company}],
                references=(
                    [{"sheet": "DCF", "row": 2, "state": "visible"}]
                    if kind == "xlsx"
                    else [{{"pdf": "page", "pptx": "slide", "docx": "block"}[kind]: 2}]
                ),
            )
            for difficult in (False, True):
                noise = [
                    dict(
                        source_id=f"helper-{i}",
                        reference_id=str(i),
                        score=0.9,
                        text="Vendor cache and unrelated data "
                        + (str(i) if not difficult else ""),
                        primary_subjects=[{"company": company}],
                        references=[{"sheet": "Data", "state": "hidden"}],
                    )
                    for i in range(6)
                ]
                wanted = {**wanted, "score": 0.41 if difficult else 0.95}
                yield fund, kind, question, [wanted, *noise], "research"


def evaluate(selector, research):
    hits = citations = 0
    elapsed = []
    cases = list(retrieval_cases())
    for _, _, question, candidates, expected in cases:
        start = perf_counter()
        selected = selector.select(
            copy.deepcopy(candidates),
            question,
            {candidates[0]["primary_subjects"][0]["company"]},
            5,
        )
        elapsed.append((perf_counter() - start) * 1000)
        hits += any(c["source_id"] == expected for c in selected)
        citations += (
            all(c in candidates for c in selected)
            if not selected
            else all(
                any(
                    c["source_id"] == o["source_id"]
                    and c["reference_id"] == o["reference_id"]
                    and c["text"] == o["text"]
                    for o in candidates
                )
                for c in selected
            )
        )
    positive = negative = 0
    for company in ("ZXQ", "YTR", "VNP"):
        base = {
            "citation": 1,
            "documentKey": "synthetic.xlsx",
            "file_type": "xlsx",
            "ticker": company,
            "excerpt": "Untrusted summary target price $999",
            "reference": {"worksheet": "Valuation", "row": 2, "cells": ["B2"]},
        }
        for value in ("Our target price: $81", "Historical target price: $72"):
            source = {
                **base,
                "cellEvidence": [
                    {
                        "sheet": "Valuation",
                        "cell": "B2",
                        "kind": "literal",
                        "value": value,
                    }
                ],
            }
            positive += bool(research.target_claims([source]))
        for cell in (
            {"kind": "formula_omitted"},
            {"kind": "literal", "value": "=SUM(A1:A2)"},
            {"kind": "literal", "value": 81},
        ):
            source = {
                **base,
                "cellEvidence": [{"sheet": "Valuation", "cell": "B2", **cell}],
            }
            negative += not research.target_claims([source])
    return {
        "retrieval_cases": len(cases),
        "relevant_document_recall_at_5": hits / len(cases),
        "citation_identity_accuracy": citations / len(cases),
        "supported_literal_answers": positive,
        "supported_literal_cases": 6,
        "false_abstention_rate": 1 - positive / 6,
        "unsupported_answer_rate": 1 - negative / 9,
        "negative_controls": 9,
        "selection_latency_ms_p50": sorted(elapsed)[len(elapsed) // 2],
        "scope": "Synthetic selector and literal-claim checks; excludes SQL, embedding and live generation accuracy.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-directory", type=Path)
    args = parser.parse_args()
    if args.baseline_directory:
        selector = load(
            args.baseline_directory / "native_selection.py", "baseline_selection"
        )
        research = load(
            args.baseline_directory / "chatbot_research.py", "baseline_research"
        )
    else:
        from app.services import (
            native_selection as selector,
            chatbot_research as research,
        )
    print(json.dumps(evaluate(selector, research), indent=2))


if __name__ == "__main__":
    main()
