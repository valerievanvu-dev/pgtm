"""Helpers for reading Parallel's Basis (citations, reasoning, confidence)."""
from __future__ import annotations

from typing import Any


def as_dict(obj: Any) -> Any:
    """SDK objects are Pydantic models; work with plain dicts everywhere else."""
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    return obj


def basis_by_field(basis: list[dict] | None) -> dict[str, dict]:
    """Index basis entries by field name. Per-element entries ('field.0') are kept too."""
    out: dict[str, dict] = {}
    for b in basis or []:
        out[b.get("field", "")] = {
            "confidence": (b.get("confidence") or "missing").lower(),
            "reasoning": b.get("reasoning") or "",
            "citations": [
                {"url": c.get("url"), "title": c.get("title") or c.get("url"), "excerpts": c.get("excerpts") or []}
                for c in (b.get("citations") or [])
            ],
        }
    return out


def candidate_fields(candidate: dict) -> tuple[dict[str, Any], dict[str, Any]]:
    """Split a FindAll candidate's `output` into (match_conditions, enrichment_values).

    The result endpoint stores match-condition results with type 'match_condition' and
    enrichment results with type 'enrichment'. Enrichments can arrive either one key per
    field or as a single object holding all fields, so both shapes are handled.
    """
    matches: dict[str, Any] = {}
    enrich: dict[str, Any] = {}
    for key, entry in (candidate.get("output") or {}).items():
        if not isinstance(entry, dict):
            enrich[key] = entry
            continue
        kind = entry.get("type")
        value = entry.get("value", entry)
        if kind == "match_condition":
            matches[key] = {"value": value, "is_matched": entry.get("is_matched")}
        elif isinstance(value, dict) and kind == "enrichment":
            enrich.update(value)
        else:
            enrich[key] = value
    return matches, enrich
