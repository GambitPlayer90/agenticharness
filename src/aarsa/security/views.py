"""Security-specific read projections consumed by any frontend."""
from __future__ import annotations

import json
from collections import Counter
from types import SimpleNamespace

from .ledger import aggregate, experiments, hypotheses, protocols


def inspect(store, kind: str, identifier: str | None = None):
    if kind in ("hunt", "audit"):
        return aggregate(store) | {"configuration": store.meta("security/campaign/config", {})}
    if kind == "protocol":
        rows=protocols(store)
        return rows if rows else {"status":"No V13 protocol fragments recorded.","legacy":aggregate(store)["legacy"]}
    if kind == "hypotheses":
        rows=[row.model_dump(mode="json") for row in hypotheses(store)]
        return rows if rows else {"status":"No V13 hypotheses recorded.","legacy":aggregate(store)["legacy"]}
    if kind == "experiments":
        rows=experiments(store)
        return rows if rows else {"status":"No V13 materializations or bound experiments recorded."}
    if kind == "findings":
        result = aggregate(store)
        rows = list(result["findings"])
        manifest = store.meta("baseline")
        if manifest is not None:
            from ..property_lab import summarize
            summary = summarize(store, {e.id for e in store.all_evidence()}, manifest)
            rows.extend(row for row in summary["rows"] if row["kind"] in ("finding", "reproduction"))
        return rows
    if kind != "semantics":
        raise ValueError("unknown security view")
    manifest = store.meta("baseline")
    if manifest is None:
        return {"status": "No workspace snapshot for this session."}
    from ..security_graph import build
    adapter = SimpleNamespace(store=store, workspace=SimpleNamespace(baseline=lambda: manifest))
    graph = build(adapter)
    feedback = []
    for record in store.db.execute("SELECT value FROM metadata WHERE key LIKE 'v12/security/feedback/%'"):
        feedback.extend(row for row in json.loads(record[0]) if row.get("baseline") == graph["baseline"])
    outcomes = Counter(row.get("outcome", "unknown") for row in feedback)
    return {"baseline": graph["baseline"], "graph_revision": graph["revision"],
        "dataflow_language_coverage": graph["dataflow_language_coverage"],
        "dataflow_converged_within_bounds": graph["dataflow_converged_within_bounds"],
        "reserve_count": len(graph["reserved_candidates"]),
        "reserve_families": sorted({row["family"] for row in graph["reserved_candidates"]}),
        "execution_review": {"observations": len(feedback), "outcomes": dict(outcomes),
            "revisions": len({row.get("graph_revision") for row in feedback}), "semantic_state_regions": "unmeasured"},
        "matched_sources": graph["matched_sources"], "unmatched_sources": graph["unmatched_sources"],
        "security_surfaces": graph["security_surfaces"], "semantic_targets": graph["semantic_targets"],
        "dataflow_complete": graph["dataflow_complete"], "dataflow_stats": graph["dataflow_stats"],
        "dataflow_paths": graph["dataflow_paths"][:256], "dataflow_unknowns": graph["dataflow_unknowns"][:256],
        "exploit_candidates": graph["exploit_candidates"][:64], "scaling_lanes": graph["scaling_lanes"][:64],
        "scaling_stop_decision": graph["exploit_synthesis"]["stop_decision"],
        "discovery": aggregate(store), "warnings": graph["warnings"], "limitations": graph["limitations"]}

