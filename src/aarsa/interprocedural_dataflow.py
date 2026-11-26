"""Bounded interprocedural abstract data-flow over Solidity compiler ASTs.

This is a deterministic may-analysis, not symbolic execution.  It propagates
source identities through explicit assignments, expression dependencies,
call arguments, return values and control dependencies.  A small call string
matches caller-originated facts across calls/returns while ambient sources
(storage and environment values) remain conservatively context independent.

The analysis intentionally reports unknown calls, inline assembly and bounds.
It never turns a flow into a vulnerability verdict.
"""
from __future__ import annotations

from collections import defaultdict, deque
from .store import digest, dumps


ENVIRONMENT_BASES = {"msg", "tx", "block"}
EXTERNAL_MEMBERS = {
    "call", "delegatecall", "staticcall", "send", "transfer",
    "transferFrom", "approve", "safeTransfer", "safeTransferFrom",
    "mint", "burn", "selfdestruct", "suicide",
}


def _children(node):
    for value in node.values():
        if isinstance(value, dict) and value.get("nodeType"):
            yield value
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict) and item.get("nodeType"):
                    yield item


def _walk(root):
    stack = [root]
    while stack:
        node = stack.pop()
        if not isinstance(node, dict):
            continue
        yield node
        stack.extend(reversed(list(_children(node))))


def _ref(node):
    """Resolve the declaration referenced by a call expression wrapper."""
    cur = node
    for _ in range(6):
        if not isinstance(cur, dict):
            return None
        target = cur.get("referencedDeclaration")
        if type(target) is int and target >= 0:
            return target
        typ = cur.get("nodeType")
        if typ in ("FunctionCallOptions", "MemberAccess"):
            cur = cur.get("expression")
        else:
            return None
    return None


def _member(node):
    cur = node
    for _ in range(6):
        if not isinstance(cur, dict):
            return ""
        if cur.get("nodeType") == "MemberAccess":
            return cur.get("memberName") or ""
        cur = cur.get("expression")
    return ""


def analyze(contexts, prefix, limit=100_000, fact_limit=250_000, context_depth=4):
    """Analyze matched AST contexts.

    Each context is ``(ast, locate)`` where ``locate(node)`` returns pinned
    source coordinates.  Returned rows are bounded and JSON serializable.
    """
    raw_functions = {}
    variables = {}
    owners = {}
    parameter_ids = set()
    return_parameter_ids = set()
    state_ids = set()

    def collect(node, owner=None):
        if not isinstance(node, dict):
            return
        typ = node.get("nodeType")
        ident = node.get("id")
        current = owner
        if typ in ("FunctionDefinition", "ModifierDefinition") and type(ident) is int:
            current = ident
            params = node.get("parameters", {}).get("parameters", [])
            returns = node.get("returnParameters", {}).get("parameters", [])
            pids = [p.get("id") for p in params if type(p.get("id")) is int]
            rids = [p.get("id") for p in returns if type(p.get("id")) is int]
            parameter_ids.update(pids)
            return_parameter_ids.update(rids)
            raw_functions[ident] = {
                "node": node, "parameters": pids, "returns": rids,
                "visibility": node.get("visibility"), "kind": typ,
                "name": node.get("name") or node.get("kind") or typ,
            }
        if typ == "VariableDeclaration" and type(ident) is int:
            owners[ident] = current
            variables[ident] = node
            if node.get("stateVariable"):
                state_ids.add(ident)
        for child in _children(node):
            collect(child, current)

    for ast, _ in contexts:
        collect(ast)

    nodes = {}
    edges = []
    edge_seen = set()
    calls = []
    unknowns = []
    sinks = []
    complete = True

    def key(ident):
        return prefix + str(ident)

    def add_node(ident, kind, *, function=None, name="", location=None, source_kind=None, sink_kind=None, **metadata):
        nonlocal complete
        if ident in nodes:
            return ident
        if len(nodes) >= limit:
            complete = False
            return ident
        row = {"id": ident, "kind": kind, "function": function, "name": name}
        if location:
            row.update(location)
        if source_kind:
            row["source_kind"] = source_kind
        if sink_kind:
            row["sink_kind"] = sink_kind
        row.update(metadata)
        nodes[ident] = row
        return ident

    def add_edge(source, target, kind, *, function=None, callsite=None, implicit=False):
        nonlocal complete
        if not source or not target:
            return
        identity = (source, target, kind, callsite, bool(implicit))
        if identity in edge_seen:
            return
        if len(edges) >= limit * 3:
            complete = False
            return
        edge_seen.add(identity)
        row = {"source": source, "target": target, "kind": kind, "function": function}
        if callsite:
            row["callsite"] = callsite
        if implicit:
            row["implicit"] = True
        edges.append(row)

    def add_sink(ident, sink_kind, function, location, name=""):
        add_node(ident, "sink", function=function, name=name or sink_kind,
                 location=location, sink_kind=sink_kind)
        if ident not in sinks:
            sinks.append(ident)
        return ident

    # Identity-based lookup avoids ambiguous source IDs across compiler units.
    location_by_object = {}
    for ast, locate in contexts:
        for item in _walk(ast):
            location_by_object[id(item)] = locate(item)

    def location(node):
        return location_by_object.get(id(node), {}) or {}

    # Declaration nodes and ambient sources exist independently of expression use.
    for ident, var in sorted(variables.items()):
        owner = owners.get(ident)
        loc = location(var)
        if ident in state_ids:
            role, source = "state_variable", "persistent_state"
        elif ident in parameter_ids:
            role = "parameter"
            fn = raw_functions.get(owner, {})
            source = "external_parameter" if fn.get("visibility") in ("public", "external") else None
        elif ident in return_parameter_ids:
            role, source = "return_parameter", None
        else:
            role, source = "local_variable", None
        add_node(key(ident), role, function=key(owner) if owner is not None else None,
                 name=var.get("name") or role, location=loc, source_kind=source)

    functions = {}
    for ident, fn in sorted(raw_functions.items()):
        fid = key(ident)
        return_id = prefix + "return:" + str(ident)
        add_node(return_id, "function_return", function=fid, name=fn["name"] + " return")
        functions[ident] = fn | {"id": fid, "return_id": return_id}
        # Named Solidity return parameters may be assigned throughout the body
        # and returned implicitly at function exit.
        for returned in fn["returns"]:
            add_edge(key(returned), return_id, "named_function_return", function=fid)

    expression_cache = {}

    def literal_component(node):
        if not isinstance(node, dict) or node.get("nodeType") != "Literal":
            return None
        value = node.get("value")
        return str(value) if value is not None and len(str(value)) <= 128 else None

    def storage_access(node):
        """Return ``(root declaration, components, index expressions)``.

        Components are stable semantic path segments. Dynamic indices retain
        declaration identity when possible and otherwise stay explicitly
        unknown; the analysis never assumes two unknown indices are disjoint.
        """
        if not isinstance(node, dict):
            return None
        typ = node.get("nodeType")
        if typ in ("Identifier", "IdentifierPath"):
            target = node.get("referencedDeclaration")
            if type(target) is int and target in state_ids:
                return target, (), []
            return None
        if typ == "MemberAccess":
            base = storage_access(node.get("expression"))
            if base:
                root, components, indices = base
                return root, components + (("field", str(node.get("memberName") or "?")),), indices
            return None
        if typ == "IndexAccess":
            base = storage_access(node.get("baseExpression"))
            if not base:
                return None
            root, components, indices = base
            index = node.get("indexExpression")
            literal = literal_component(index)
            refs = sorted({
                item.get("referencedDeclaration") for item in _walk(index)
                if item.get("nodeType") in ("Identifier", "IdentifierPath", "MemberAccess")
                and type(item.get("referencedDeclaration")) is int
            }) if isinstance(index, dict) else []
            value = ("literal", literal) if literal is not None else (("declaration", str(refs[0])) if len(refs) == 1 else ("dynamic", "?"))
            return root, components + (value,), indices + ([index] if isinstance(index, dict) else [])
        return None

    def path_node(node, function):
        access = storage_access(node)
        if not access:
            return None, [], None
        root, components, index_nodes = access
        if not components:
            return key(root), index_nodes, root
        serial = [[kind, value] for kind, value in components]
        path_id = prefix + "storage:" + str(root) + ":" + digest(dumps(serial).encode())[:24]
        display = variables[root].get("name") or ("state_" + str(root))
        for kind, value in components:
            display += ("." + value) if kind == "field" else ("[" + (value if kind != "dynamic" else "?") + "]")
        add_node(path_id, "storage_path", function=None, name=display, location=location(node),
                 source_kind="persistent_state", root_declaration=key(root), components=serial,
                 alias_class=key(root) + ":" + dumps(serial))
        return path_id, index_nodes, root

    def expression(node, function, controls=()):
        nonlocal complete
        if not isinstance(node, dict):
            return None
        ident = node.get("id")
        typ = node.get("nodeType", "expression")
        cache_key = (id(node), function)
        if cache_key in expression_cache:
            return expression_cache[cache_key]
        eid = prefix + "expr:" + (str(ident) if type(ident) is int else str(id(node)))
        expression_cache[cache_key] = eid
        add_node(eid, "expression", function=function, name=typ, location=location(node))

        if typ in ("Identifier", "IdentifierPath"):
            target = node.get("referencedDeclaration")
            if type(target) is int and target in variables:
                add_edge(key(target), eid, "reference", function=function)
            return eid

        if typ == "MemberAccess":
            base = node.get("expression", {})
            base_name = base.get("name") if isinstance(base, dict) else None
            member = node.get("memberName") or ""
            if base_name in ENVIRONMENT_BASES:
                bid = prefix + "builtin:" + base_name + "." + member
                category = ("authority_context" if base_name in ("msg", "tx") and member in ("sender", "origin")
                            else "transaction_value" if base_name == "msg" and member == "value"
                            else "environment")
                add_node(bid, "builtin", function=None, name=base_name + "." + member,
                         location=location(node), source_kind=category)
                add_edge(bid, eid, "environment_read", function=function)
            else:
                path, indices, _ = path_node(node, function)
                if path:
                    add_edge(path, eid, "storage_path_read", function=function)
                    for index in indices:
                        add_edge(expression(index, function, controls), eid, "storage_index", function=function)
                else:
                    add_edge(expression(base, function, controls), eid, "member_base", function=function)
            return eid

        if typ == "IndexAccess":
            path, indices, _ = path_node(node, function)
            if path:
                add_edge(path, eid, "storage_path_read", function=function)
                for index in indices:
                    add_edge(expression(index, function, controls), eid, "storage_index", function=function)
            else:
                for child in _children(node):
                    add_edge(expression(child, function, controls), eid, "expression_dependency", function=function)
            return eid

        if typ == "Assignment" or (typ == "UnaryOperation" and node.get("operator") in ("++", "--", "delete")):
            op = node.get("operator") or "="
            lhs = node.get("leftHandSide") if typ == "Assignment" else node.get("subExpression")
            targets, indices = lvalues(lhs, function, controls)
            rhs = expression(node.get("rightHandSide"), function, controls) if typ == "Assignment" else None
            if rhs:
                add_edge(rhs, eid, "assignment_value", function=function)
            if op not in ("=", "delete"):
                for target in targets:
                    add_edge(target, eid, "prior_value", function=function)
            if not targets:
                unknowns.append({"function": function, "kind": "unresolved_lvalue", **location(node)})
            for target in targets:
                add_edge(eid, target, "assignment", function=function)
                # Preserve direct RHS-to-target edge for existing consumers;
                # the expression edge also represents compound/unary effects.
                if rhs:
                    add_edge(rhs, target, "assignment", function=function)
                for control in controls:
                    add_edge(control, target, "control_dependency", function=function, implicit=True)
                target_row = nodes.get(target, {})
                root_key = target_row.get("root_declaration", target)
                target_num = int(root_key.rsplit(":", 1)[-1]) if root_key.rsplit(":", 1)[-1].isdigit() else None
                if target_num in state_ids:
                    sid = prefix + "sink:state_write:" + (str(ident) if type(ident) is int else str(id(node))) + ":" + str(target_num) + ":" + digest(target.encode())[:12]
                    add_sink(sid, "state_write", function, location(node), variables[target_num].get("name") or "state")
                    if sid in nodes:
                        nodes[sid].update(operator=op, storage_target=target, reset=op == "delete")
                    add_edge(eid, sid, "write_value", function=function)
                    for idx in indices:
                        add_edge(idx, sid, "write_index", function=function)
                    for control in controls:
                        add_edge(control, sid, "write_control", function=function, implicit=True)
            return eid

        if typ == "FunctionCall":
            args = [expression(x, function, controls) for x in node.get("arguments", [])]
            callsite = eid
            target = _ref(node.get("expression"))
            member = _member(node.get("expression"))
            base_expr = node.get("expression", {})
            while isinstance(base_expr, dict) and base_expr.get("nodeType") == "FunctionCallOptions":
                for option in base_expr.get("options", []):
                    args.append(expression(option, function, controls))
                base_expr = base_expr.get("expression", {})
            direct_name = base_expr.get("name") if isinstance(base_expr, dict) else ""
            if target in functions:
                callee = functions[target]
                for actual, formal in zip(args, callee["parameters"]):
                    add_edge(actual, key(formal), "actual_to_formal", function=function, callsite=callsite)
                add_edge(callee["return_id"], eid, "return_to_callsite", function=function, callsite=callsite)
                calls.append({"caller": function, "callee": callee["id"], "callsite": callsite,
                              "kind": "internal", **location(node)})
            elif direct_name not in ("require", "assert", "revert"):
                unknowns.append({"function": function, "callsite": callsite,
                                 "kind": "unresolved_or_dynamic_call", **location(node)})
            if direct_name in ("require", "assert"):
                sid = prefix + "sink:guard:" + (str(ident) if type(ident) is int else str(id(node)))
                add_sink(sid, "security_guard", function, location(node), direct_name)
                for arg in args[:1]:
                    add_edge(arg, sid, "guard_condition", function=function)
            external = member in EXTERNAL_MEMBERS or (
                isinstance(base_expr, dict) and base_expr.get("nodeType") == "MemberAccess" and target not in functions
            )
            if external:
                sid = prefix + "sink:interaction:" + (str(ident) if type(ident) is int else str(id(node)))
                add_sink(sid, "external_interaction", function, location(node), member or "external call")
                base = base_expr.get("expression") if isinstance(base_expr, dict) else None
                add_edge(expression(base, function, controls), sid, "interaction_target", function=function)
                for arg in args:
                    add_edge(arg, sid, "interaction_argument", function=function)
                for control in controls:
                    add_edge(control, sid, "interaction_control", function=function, implicit=True)
            # A known internal call's result is connected only through the
            # callee return summary.  Direct argument-to-result edges would
            # bypass call/return matching and create cross-call pollution.
            if target not in functions:
                for arg in args:
                    add_edge(arg, eid, "unknown_call_dependency", function=function)
            return eid

        # All other expressions receive explicit operand dependencies.
        for child in _children(node):
            add_edge(expression(child, function, controls), eid, "expression_dependency", function=function)
        return eid

    def lvalues(node, function, controls=()):
        if not isinstance(node, dict):
            return [], []
        typ = node.get("nodeType")
        if typ in ("Identifier", "IdentifierPath", "MemberAccess", "IndexAccess"):
            path, index_nodes, root = path_node(node, function)
            if path and root in state_ids:
                return [path], [expression(x, function, controls) for x in index_nodes]
            target = node.get("referencedDeclaration")
            return ([key(target)] if type(target) is int and target in variables else []), []
        if typ in ("TupleExpression",):
            targets, indices = [], []
            for item in node.get("components", []):
                ts, ix = lvalues(item, function, controls)
                targets += ts
                indices += ix
            return targets, indices
        return [], []

    def scan(node, function, controls=()):
        if not isinstance(node, dict):
            return
        typ = node.get("nodeType")
        if typ in ("Block", "UncheckedBlock"):
            for stmt in node.get("statements", []):
                scan(stmt, function, controls)
            return
        if typ == "IfStatement":
            cond = expression(node.get("condition"), function, controls)
            sid = prefix + "sink:branch:" + str(node.get("id", id(node)))
            add_sink(sid, "branch_condition", function, location(node), "if")
            add_edge(cond, sid, "branch_condition", function=function)
            scan(node.get("trueBody"), function, controls + ((cond,) if cond else ()))
            scan(node.get("falseBody"), function, controls + ((cond,) if cond else ()))
            return
        if typ in ("ForStatement", "WhileStatement", "DoWhileStatement"):
            cond_node = node.get("condition")
            cond = expression(cond_node, function, controls) if cond_node else None
            if cond:
                sid = prefix + "sink:branch:" + str(node.get("id", id(node)))
                add_sink(sid, "branch_condition", function, location(node), typ)
                add_edge(cond, sid, "branch_condition", function=function)
            scan(node.get("initializationExpression"), function, controls)
            scan(node.get("body"), function, controls + ((cond,) if cond else ()))
            scan(node.get("loopExpression"), function, controls + ((cond,) if cond else ()))
            return
        if typ == "VariableDeclarationStatement":
            value = expression(node.get("initialValue"), function, controls)
            for decl in node.get("declarations", []):
                if isinstance(decl, dict) and type(decl.get("id")) is int:
                    add_edge(value, key(decl["id"]), "declaration_assignment", function=function)
                    for control in controls:
                        add_edge(control, key(decl["id"]), "control_dependency", function=function, implicit=True)
            return
        if typ == "Return":
            value = expression(node.get("expression"), function, controls)
            fn_num = int(function.rsplit(":", 1)[-1]) if function and function.rsplit(":", 1)[-1].isdigit() else None
            if fn_num in functions:
                add_edge(value, functions[fn_num]["return_id"], "function_return", function=function)
                for control in controls:
                    add_edge(control, functions[fn_num]["return_id"], "return_control", function=function, implicit=True)
            return
        if typ == "InlineAssembly":
            unknowns.append({"function": function, "kind": "inline_assembly_effect", **location(node)})
            return
        if typ in ("ExpressionStatement", "EmitStatement"):
            expression(node.get("expression") or node.get("eventCall"), function, controls)
            return
        if typ in ("Assignment", "FunctionCall", "UnaryOperation"):
            expression(node, function, controls)
            return
        for child in _children(node):
            scan(child, function, controls)

    for ident, fn in sorted(functions.items()):
        scan(fn["node"].get("body"), fn["id"])
        for invocation in fn["node"].get("modifiers", []):
            target = _ref(invocation.get("modifierName", {}))
            if target in functions:
                callsite = prefix + "modifier:" + str(invocation.get("id", id(invocation)))
                add_node(callsite, "callsite", function=fn["id"], name="modifier", location=location(invocation))
                args = [expression(x, fn["id"]) for x in invocation.get("arguments", [])]
                for actual, formal in zip(args, functions[target]["parameters"]):
                    add_edge(actual, key(formal), "actual_to_formal", function=fn["id"], callsite=callsite)
                calls.append({"caller": fn["id"], "callee": functions[target]["id"], "callsite": callsite,
                              "kind": "modifier", **location(invocation)})

    # Context-aware fixed point.  Facts are origin identities, not concrete
    # values; no path predicates or numeric constraints are solved.
    adjacency = defaultdict(list)
    for edge in edges:
        adjacency[edge["source"]].append(edge)
    sources = sorted(nid for nid, row in nodes.items() if row.get("source_kind"))
    seen = set()
    parents = {}
    queue = deque()
    for origin in sources:
        fact = (origin, origin, ())
        seen.add(fact)
        queue.append(fact)
    fact_complete = True
    while queue:
        node_id, origin, context = queue.popleft()
        for edge in adjacency.get(node_id, ()):
            next_context = context
            if edge["kind"] == "actual_to_formal":
                callsite = edge.get("callsite")
                if callsite:
                    if len(context) >= context_depth:
                        fact_complete = False
                        next_context = context[-(context_depth - 1):] + (callsite,) if context_depth > 1 else (callsite,)
                    else:
                        next_context = context + (callsite,)
            elif edge["kind"] == "return_to_callsite":
                callsite = edge.get("callsite")
                if context:
                    if context[-1] != callsite:
                        continue
                    next_context = context[:-1]
                # Empty context represents an ambient value produced inside a
                # callee; conservatively permit it to return to any callsite.
            fact = (edge["target"], origin, next_context)
            if fact in seen:
                continue
            if len(seen) >= fact_limit:
                fact_complete = False
                queue.clear()
                break
            seen.add(fact)
            parents[fact] = ((node_id, origin, context), edge)
            queue.append(fact)

    by_node = defaultdict(set)
    contexts_by_pair = defaultdict(set)
    for node_id, origin, context in seen:
        by_node[node_id].add(origin)
        contexts_by_pair[(node_id, origin)].add(context)

    facts = []
    paths = []
    for sink in sorted(sinks):
        sink_row = nodes.get(sink, {})
        for origin in sorted(by_node.get(sink, ())):
            contexts = sorted(contexts_by_pair[(sink, origin)], key=lambda x: (len(x), x))
            facts.append({
                "source": origin, "source_kind": nodes.get(origin, {}).get("source_kind"),
                "sink": sink, "sink_kind": sink_row.get("sink_kind"),
                "function": sink_row.get("function"), "contexts": len(contexts),
            })
            if len(paths) >= min(limit, 4096):
                complete = False
                continue
            context = contexts[0]
            cursor = (sink, origin, context)
            route = []
            visited = set()
            while cursor in parents and len(route) < 128 and cursor not in visited:
                visited.add(cursor)
                previous, edge = parents[cursor]
                route.append({"source": edge["source"], "target": edge["target"], "kind": edge["kind"],
                              **({"callsite": edge["callsite"]} if edge.get("callsite") else {}),
                              **({"implicit": True} if edge.get("implicit") else {})})
                cursor = previous
            route.reverse()
            paths.append({
                "source": origin, "source_kind": nodes.get(origin, {}).get("source_kind"),
                "sink": sink, "sink_kind": sink_row.get("sink_kind"),
                "function": sink_row.get("function"), "call_context": list(context),
                "edges": route, "truncated": cursor in parents,
                "authority": "abstract may-flow; not path feasibility or exploitability",
            })

    summaries = []
    for ident, fn in sorted(functions.items()):
        fid = fn["id"]
        fn_nodes = [row for row in nodes.values() if row.get("function") == fid]
        fn_sinks = [row for row in fn_nodes if row.get("sink_kind")]
        summaries.append({
            "function": fid, "name": fn["name"], "visibility": fn["visibility"],
            "parameters": [key(x) for x in fn["parameters"]],
            "returns": [key(x) for x in fn["returns"]],
            "callees": sorted({x["callee"] for x in calls if x["caller"] == fid}),
            "sink_kinds": sorted({x["sink_kind"] for x in fn_sinks}),
            "source_kinds_reaching_sinks": sorted({
                nodes.get(origin, {}).get("source_kind")
                for sink in fn_sinks for origin in by_node.get(sink["id"], ())
                if nodes.get(origin, {}).get("source_kind")
            }),
            "unknown_effects": sorted({x["kind"] for x in unknowns if x.get("function") == fid}),
        })

    return {
        "nodes": list(nodes.values()), "edges": edges, "calls": calls,
        "facts": facts, "paths": paths, "summaries": summaries,
        "unknowns": unknowns, "complete": bool(complete and fact_complete),
        "converged_within_bounds": bool(complete and fact_complete),
        "language_coverage": "partial",
        "stats": {
            "nodes": len(nodes), "edges": len(edges), "facts": len(seen),
            "sink_facts": len(facts), "paths": len(paths),
            "context_depth": context_depth, "fact_limit": fact_limit,
        },
        "limitations": [
            "May-analysis over compiler AST identities; it does not solve path predicates or numeric constraints. Convergence is not language-feature coverage.",
            "Storage paths are field sensitive; dynamic index aliases, dynamic dispatch, inline assembly and unresolved calls remain explicit unknowns.",
            "Caller-originated facts use bounded call strings; ambient storage/environment values are conservatively context independent.",
            "Control dependencies are implicit-flow candidates, not proof that a branch is feasible or attacker controlled.",
        ],
    }
