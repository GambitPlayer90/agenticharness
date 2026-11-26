"""Bounded dominator, post-dominator, loop and control-dependence analysis."""
from __future__ import annotations

from collections import defaultdict


def _fixed_dominators(vertices, starts, predecessors, limit):
    universe = set(vertices)
    dom = {v: ({v} if v in starts else set(universe)) for v in vertices}
    changed = True
    steps = 0
    while changed and steps < limit:
        changed = False
        steps += 1
        for vertex in vertices:
            if vertex in starts:
                continue
            incoming = [dom[x] for x in predecessors.get(vertex, ()) if x in dom]
            value = {vertex} | (set.intersection(*incoming) if incoming else set())
            if value != dom[vertex]:
                dom[vertex] = value
                changed = True
    return dom, not changed


def _immediate(sets, roots):
    result = {}
    for vertex, values in sets.items():
        strict = values - {vertex}
        if not strict or vertex in roots:
            result[vertex] = None
            continue
        # The immediate dominator is the strict dominator not dominating any
        # other strict dominator closer to the vertex.
        candidates = [x for x in strict if not any(x in sets[y] for y in strict if y != x)]
        result[vertex] = sorted(candidates)[0] if candidates else max(strict, key=lambda x: len(sets[x]))
    return result


def _scc(vertices, successors):
    index = 0
    stack = []
    on_stack = set()
    indices = {}
    low = {}
    groups = []

    def visit(v):
        nonlocal index
        indices[v] = low[v] = index
        index += 1
        stack.append(v)
        on_stack.add(v)
        for w in successors.get(v, ()):
            if w not in indices:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], indices[w])
        if low[v] == indices[v]:
            group = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                group.append(w)
                if w == v:
                    break
            groups.append(sorted(group))

    for vertex in vertices:
        if vertex not in indices:
            visit(vertex)
    return groups


def analyze(nodes, edges, row_limit=100_000):
    by_function = defaultdict(list)
    edge_by_function = defaultdict(list)
    for node in nodes:
        by_function[node.get("function")].append(node)
    for edge in edges:
        edge_by_function[edge.get("function")].append(edge)
    summaries = []
    dominator_rows = []
    control_rows = []
    loop_rows = []
    complete = True
    for function in sorted(set(by_function) | set(edge_by_function), key=str):
        ns = by_function[function]
        es = edge_by_function[function]
        vertices = sorted({x["id"] for x in ns})
        if not vertices:
            continue
        succ = defaultdict(set)
        pred = defaultdict(set)
        edge_kinds = defaultdict(set)
        for edge in es:
            a, b = edge.get("source"), edge.get("target")
            if a in vertices and b in vertices:
                succ[a].add(b)
                pred[b].add(a)
                edge_kinds[(a, b)].add(edge.get("kind", "next"))
        entries = {x["id"] for x in ns if x.get("kind") == "entry"}
        exits = {x["id"] for x in ns if x.get("kind") == "exit"}
        if not entries:
            entries = {vertices[0]}
        if not exits:
            exits = {vertices[-1]}
        bound = max(100, len(vertices) * 4)
        dom, dom_complete = _fixed_dominators(vertices, entries, pred, bound)
        post, post_complete = _fixed_dominators(vertices, exits, succ, bound)
        complete = complete and dom_complete and post_complete
        idom = _immediate(dom, entries)
        ipost = _immediate(post, exits)
        for vertex in vertices:
            if len(dominator_rows) >= row_limit:
                complete = False
                break
            dominator_rows.append({
                "function": function, "node": vertex, "immediate_dominator": idom.get(vertex),
                "immediate_postdominator": ipost.get(vertex), "dominators": sorted(dom.get(vertex, ())),
                "postdominators": sorted(post.get(vertex, ())),
            })
        back_edges = []
        for source in vertices:
            for target in succ[source]:
                if target in dom.get(source, ()):
                    back_edges.append((source, target))
        for source, header in back_edges:
            members = {header, source}
            work = [source]
            while work:
                current = work.pop()
                for incoming in pred.get(current, ()):
                    if incoming not in members:
                        members.add(incoming)
                        work.append(incoming)
            loop_rows.append({
                "function": function, "header": header, "back_edge_source": source,
                "members": sorted(members), "exits": sorted({b for a in members for b in succ.get(a, ()) if b not in members}),
                "kind": "natural_loop",
            })
        # Ferrante-style control-dependence approximation using the immediate
        # post-dominator tree. Branch labels remain explicit path predicates.
        for branch in vertices:
            join = ipost.get(branch)
            for successor in succ.get(branch, ()):
                if successor in post.get(branch, ()):
                    continue
                runner = successor
                visited = set()
                while runner is not None and runner != join and runner not in visited:
                    visited.add(runner)
                    control_rows.append({
                        "function": function, "controller": branch, "dependent": runner,
                        "edge_kinds": sorted(edge_kinds.get((branch, successor), ())),
                        "join": join, "kind": "control_dependency",
                    })
                    runner = ipost.get(runner)
                    if len(control_rows) >= row_limit:
                        complete = False
                        break
        sccs = _scc(vertices, succ)
        summaries.append({
            "function": function, "nodes": len(vertices), "edges": sum(len(x) for x in succ.values()),
            "natural_loops": len(back_edges), "cyclic_regions": sum(len(x) > 1 for x in sccs),
            "branch_nodes": sum(len(succ[x]) > 1 for x in vertices),
            "dominator_complete": dom_complete, "postdominator_complete": post_complete,
        })
    return {
        "summaries": summaries[:row_limit], "dominators": dominator_rows[:row_limit],
        "control_dependencies": control_rows[:row_limit], "loops": loop_rows[:row_limit],
        "complete": complete,
        "limitations": [
            "Dominance and control dependence are over the structural CFG, not feasible EVM paths.",
            "Exceptional external-call and assembly successors remain conservative or unknown.",
        ],
    }
