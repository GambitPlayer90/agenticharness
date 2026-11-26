"""Deterministic security-oriented views over the compiler-bound graph.

The views in this module are investigation targets, not vulnerability verdicts.
They deliberately retain uncertainty and use only source-located compiler AST
facts already bound to the pinned workspace snapshot.
"""
from __future__ import annotations

from collections import defaultdict

from .store import digest, dumps


EXTERNAL_KINDS = {
    "external_call",
    "low_level_call",
    "delegatecall",
    "staticcall",
    "value_transfer",
    "token_interaction",
    "contract_creation",
    "selfdestruct",
}


def _target(kind, function, event, priority, question):
    location = {k: event[k] for k in ("path", "line", "end_line", "source_sha") if k in event}
    identity = digest(dumps([kind, function, location, event.get("operation")]).encode())[:32]
    return {
        "id": "semantic:" + identity,
        "kind": kind,
        "function": function,
        "priority": priority,
        "question": question,
        "location": location,
        "authority": "deterministic investigation target; not a vulnerability finding",
    }


def derive(nodes, edges, events):
    """Produce bounded, explainable investigation surfaces.

    Ordering uses compiler source offsets within one function. It does not model
    feasible paths, aliases, modifiers' runtime behavior, or dynamic dispatch.
    """
    declarations = {n["id"]: n for n in nodes}
    by_function = defaultdict(list)
    edge_by_function = defaultdict(list)
    for event in events:
        owner = event.get("function")
        if owner in declarations:
            by_function[owner].append(event)
    for edge in edges:
        if edge.get("source") in declarations:
            edge_by_function[edge["source"]].append(edge)

    surfaces = []
    targets = []
    for function in sorted(set(by_function) | set(edge_by_function)):
        fn = declarations.get(function, {})
        fn_events = sorted(by_function[function], key=lambda x: (x.get("byte_offset", -1), x.get("kind", "")))
        fn_edges = edge_by_function[function]
        writes = sorted((e for e in fn_edges if e.get("kind") in ("write", "read_write")), key=lambda x: x.get("byte_offset", -1))
        auth = [e for e in fn_events if e.get("kind") == "authority_context"]
        external = [e for e in fn_events if e.get("kind") in EXTERNAL_KINDS]
        modifiers = fn.get("modifiers", [])

        for event in external:
            later = [e for e in writes if e.get("byte_offset", -1) > event.get("byte_offset", -1)]
            if later and event.get("kind") not in ("staticcall",):
                surface = {
                    "kind": "interaction_before_state_write",
                    "function": function,
                    "function_name": fn.get("name", ""),
                    "interaction": event,
                    "later_writes": [e.get("target") for e in later[:32]],
                    "confidence": "structural",
                    "limitation": "Source order only; path feasibility, reentrancy reachability and storage aliases are unknown.",
                }
                surfaces.append(surface)
                targets.append(_target(
                    surface["kind"], function, event, 5,
                    "Determine whether the external interaction can re-enter or otherwise observe inconsistent state before the later writes; establish reachability, guards and a negative control.",
                ))
            if event.get("kind") == "delegatecall":
                surfaces.append({
                    "kind": "delegatecall_boundary", "function": function,
                    "function_name": fn.get("name", ""), "interaction": event,
                    "confidence": "structural",
                    "limitation": "Implementation target, storage compatibility and caller-controlled calldata are not resolved.",
                })
                targets.append(_target(
                    "delegatecall_boundary", function, event, 5,
                    "Resolve the delegatecall target, upgrade authority, storage layout compatibility, initialization state and caller influence over calldata.",
                ))
            elif event.get("kind") in ("value_transfer", "token_interaction"):
                targets.append(_target(
                    "asset_flow_boundary", function, event, 4,
                    "Reconcile the asset movement with accounting state, units, rounding, authorization, callbacks and failure handling.",
                ))

        sensitive = bool(writes or external)
        externally_reachable = fn.get("visibility") in ("public", "external")
        if sensitive and externally_reachable and not auth and not modifiers:
            anchor = (external or writes or [{"path": fn.get("path"), "line": fn.get("line"), "source_sha": fn.get("source_sha")}])[0]
            surfaces.append({
                "kind": "authority_review_surface", "function": function,
                "function_name": fn.get("name", ""), "visibility": fn.get("visibility"),
                "writes": [e.get("target") for e in writes[:32]],
                "interactions": [e.get("kind") for e in external[:32]],
                "confidence": "structural",
                "limitation": "Absence of a recognized modifier or msg.sender/tx.origin read is not absence of authorization.",
            })
            targets.append(_target(
                "authority_review_surface", function, anchor, 4,
                "Establish the effective authorization path, including inherited modifiers, internal callers and indirect role checks; do not infer missing access control from this hint alone.",
            ))

        for event in auth:
            if event.get("operation") == "tx.origin":
                surfaces.append({
                    "kind": "tx_origin_dependency", "function": function,
                    "function_name": fn.get("name", ""), "event": event,
                    "confidence": "compiler_ast",
                    "limitation": "Use may be informational rather than authorizing; inspect the exact expression and callers.",
                })
                targets.append(_target(
                    "tx_origin_dependency", function, event, 4,
                    "Determine whether tx.origin influences authorization or asset flow and test an intermediary-caller control.",
                ))

    # Exact target identity removes duplicates without pretending different
    # locations or operations are semantically equivalent.
    unique = {row["id"]: row for row in targets}
    ordered_targets = sorted(unique.values(), key=lambda x: (-x["priority"], x["id"]))
    return surfaces[:100_000], ordered_targets[:100_000]

