"""Closed-schema decision telemetry: never accept free text or source identity."""

import math
from app import observability

ENUMS = {
    "strategy": {"native_intent_vector", "legacy_vector", "legacy_target", "local"},
    "ranking": {"intent_visibility_vector_dedup", "vector"},
    "intent": {"thesis", "target", "general"},
    "reason": {
        "invalid_reference",
        "empty_excerpt",
        "company_mismatch",
        "no_literal_target",
        "no_explicit_thesis",
        "formula_or_unverified_cells",
        "no_sources",
        "portfolio_unavailable",
        "model_disabled",
        "holdings_unavailable",
        "period_required",
    },
    "outcome": {
        "started",
        "guard_answered",
        "guard_abstained",
        "model_generated",
        "model_rejected",
        "clarification",
        "scope_rejected",
        "error",
    },
    "path": {"deterministic", "model"},
}
COUNTS = {
    "candidate_count",
    "selected_count",
    "candidate_limit",
    "per_section_limit",
    "duplicate_count",
    "helper_count",
    "company_count",
    "rejected_count",
}
FLAGS = {"candidate_limited", "company_filter", "workbook_filter"}


def record(**values):
    span = observability.current_span()
    for key, value in values.items():
        if key in ENUMS and isinstance(value, str) and value in ENUMS[key]:
            span.set_attribute("research." + key, value)
        elif key in COUNTS and type(value) is int and 0 <= value <= 100000:
            span.set_attribute("research." + key, value)
        elif key in FLAGS and type(value) is bool:
            span.set_attribute("research." + key, value)
        elif (
            key in {"score_min", "score_max"}
            and type(value) in {int, float}
            and math.isfinite(value)
        ):
            span.set_attribute("research." + key, max(-1.0, min(1.0, value)))
