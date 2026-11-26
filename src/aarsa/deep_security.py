"""Deep, bounded Solidity/EVM semantics without symbolic execution.

The analysis deliberately models reusable bug *classes*: field-sensitive
storage access, possible aliases, compiler-resolved and type-directed dispatch,
proxy/storage compatibility, Yul/bytecode effects, lossy numeric pipelines,
composite identity binding and multi-step state composition.  It contains no
protocol names, deployed addresses, incident constants or exploit signatures.

Every output is an investigation obligation or may-relation.  Concrete path
reachability and exploitability still require execution and causal controls.
"""
from __future__ import annotations

from collections import defaultdict
import re

from .store import digest, dumps


ASSET_MEMBERS = {
    "transfer", "transferFrom", "safeTransfer", "safeTransferFrom", "send",
    "mint", "burn", "deposit", "withdraw", "redeem", "claim", "trade", "swap",
}
EXTERNAL_MEMBERS = ASSET_MEMBERS | {"call", "delegatecall", "staticcall", "approve"}
ROUND_RE = re.compile(r"(?:mul|div).*(?:up|down|ceil|floor)|(?:up|down|ceil|floor).*(?:mul|div)", re.I)
CONSTRUCTION_RE = re.compile(r"(?:deploy|create|compute|get|derive|resolve).*(?:address|pool|market|vault|pair|contract)|(?:address|pool|market|vault|pair|contract).*(?:for|of)", re.I)
INVERSE_VERBS = {
    "deposit": "withdraw", "withdraw": "deposit", "mint": "redeem", "redeem": "mint",
    "enter": "exit", "exit": "enter", "stake": "unstake", "unstake": "stake",
    "wrap": "unwrap", "unwrap": "wrap", "borrow": "repay", "repay": "borrow",
    "buy": "sell", "sell": "buy", "add": "remove", "remove": "add",
}


def _all_children(node):
    if not isinstance(node, dict):
        return
    for value in node.values():
        if isinstance(value, dict):
            yield value
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    yield item


def _walk(root):
    stack = [root]
    while stack:
        node = stack.pop()
        if not isinstance(node, dict):
            continue
        yield node
        stack.extend(reversed(list(_all_children(node))))


def _call_base(node):
    cur = node
    for _ in range(8):
        if not isinstance(cur, dict):
            return {}
        if cur.get("nodeType") == "FunctionCallOptions":
            cur = cur.get("expression")
            continue
        return cur
    return {}


def _call_name(node):
    expr = _call_base(node.get("expression", {}) if isinstance(node, dict) else {})
    return str(expr.get("memberName") or expr.get("name") or "")


def _call_target(node):
    cur = _call_base(node.get("expression", {}) if isinstance(node, dict) else {})
    target = cur.get("referencedDeclaration") if isinstance(cur, dict) else None
    return target if type(target) is int and target >= 0 else None


def _refs(node):
    result = set()
    for item in _walk(node):
        if item.get("nodeType") in ("Identifier", "IdentifierPath", "MemberAccess"):
            target = item.get("referencedDeclaration")
            if type(target) is int and target >= 0:
                result.add(target)
    return result


def _literal(node):
    if not isinstance(node, dict) or node.get("nodeType") != "Literal":
        return None
    raw = node.get("value")
    try:
        value = int(raw, 0) if isinstance(raw, str) else int(raw)
        return value if value.bit_length() <= 256 else None
    except (TypeError, ValueError):
        return None


def _shape(node, depth=0):
    if not isinstance(node, dict) or depth > 6:
        return "?"
    typ = node.get("nodeType", "?")
    if typ == "Literal":
        return "literal"
    if typ in ("Identifier", "IdentifierPath"):
        return "decl:" + str(node.get("referencedDeclaration", "?"))
    if typ == "MemberAccess":
        return _shape(node.get("expression"), depth + 1) + "." + str(node.get("memberName", "?"))
    if typ == "IndexAccess":
        return _shape(node.get("baseExpression"), depth + 1) + "[" + _shape(node.get("indexExpression"), depth + 1) + "]"
    if typ == "BinaryOperation":
        return "(" + _shape(node.get("leftExpression"), depth + 1) + str(node.get("operator", "?")) + _shape(node.get("rightExpression"), depth + 1) + ")"
    if typ == "FunctionCall":
        return _call_name(node) + "(" + ",".join(_shape(x, depth + 1) for x in node.get("arguments", [])[:8]) + ")"
    return typ


def _direction(name):
    folded = name.casefold()
    if "ceil" in folded or folded.endswith("up") or "roundup" in folded:
        return "up"
    if "floor" in folded or folded.endswith("down") or "rounddown" in folded:
        return "down"
    return "truncating_or_unknown"


def _numeric_type(node):
    if not isinstance(node, dict):
        return ""
    return str(node.get("typeDescriptions", {}).get("typeString") or "")


def _root_decl(node):
    if not isinstance(node, dict):
        return None
    typ = node.get("nodeType")
    if typ in ("Identifier", "IdentifierPath"):
        target = node.get("referencedDeclaration")
        return target if type(target) is int and target >= 0 else None
    if typ == "MemberAccess":
        return _root_decl(node.get("expression"))
    if typ == "IndexAccess":
        return _root_decl(node.get("baseExpression"))
    return None


def _index_component(node):
    value = _literal(node)
    if value is not None:
        return "literal:" + str(value)
    refs = sorted(_refs(node))
    return "decl:" + str(refs[0]) if len(refs) == 1 else "dynamic"


def _access_path(node, variables):
    if not isinstance(node, dict):
        return None
    typ = node.get("nodeType")
    if typ in ("Identifier", "IdentifierPath"):
        target = node.get("referencedDeclaration")
        if type(target) is int and target in variables:
            return target, (variables[target].get("name") or ("decl_" + str(target)),)
        return None
    if typ == "MemberAccess":
        base = _access_path(node.get("expression"), variables)
        return (base[0], base[1] + ("field:" + str(node.get("memberName") or "?"),)) if base else None
    if typ == "IndexAccess":
        base = _access_path(node.get("baseExpression"), variables)
        return (base[0], base[1] + ("index:" + _index_component(node.get("indexExpression")),)) if base else None
    return None


def _location_key(row):
    return (row.get("source_sha"), row.get("byte_offset"), row.get("kind"), row.get("function"))


def _disassemble(bytecode, cap=200_000):
    if not isinstance(bytecode, str):
        return {"length": 0, "effects": [], "selectors": [], "blocks": [], "edges": [], "unknown_jumps": [], "truncated": False}
    raw = bytecode[2:] if bytecode.startswith("0x") else bytecode
    if not raw or len(raw) % 2 or not re.fullmatch(r"[0-9a-fA-F]+", raw):
        return {"length": 0, "effects": [], "selectors": [], "blocks": [], "edges": [], "unknown_jumps": [], "truncated": False}
    data = bytes.fromhex(raw)
    effects = []
    instructions = []
    selectors = set()
    names = {
        0x00: "stop", 0x01: "add", 0x02: "mul", 0x03: "sub", 0x04: "div", 0x05: "sdiv",
        0x06: "mod", 0x07: "smod", 0x08: "addmod", 0x09: "mulmod", 0x0a: "exp",
        0x10: "lt", 0x11: "gt", 0x12: "slt", 0x13: "sgt", 0x14: "eq", 0x15: "iszero",
        0x16: "and", 0x17: "or", 0x18: "xor", 0x19: "not", 0x1a: "byte", 0x1b: "shl", 0x1c: "shr", 0x1d: "sar",
        0x20: "keccak256", 0x54: "sload", 0x55: "sstore", 0x56: "jump", 0x57: "jumpi",
        0x5b: "jumpdest",
        0x5c: "tload", 0x5d: "tstore", 0xa0: "log0", 0xa1: "log1", 0xa2: "log2",
        0xf0: "create", 0xf1: "call", 0xf2: "callcode", 0xf3: "return",
        0xf4: "delegatecall", 0xf5: "create2", 0xfa: "staticcall", 0xfd: "revert", 0xff: "selfdestruct",
    }
    pc = 0
    steps = 0
    while pc < len(data) and steps < cap:
        op = data[pc]
        start = pc
        pc += 1
        steps += 1
        if 0x60 <= op <= 0x7f:
            size = op - 0x5f
            value = data[pc:pc + size]
            instructions.append({"pc": start, "op": "push" + str(size), "argument": "0x" + value.hex(),
                                 "next": pc + size})
            if size == 4 and len(value) == 4:
                selectors.add("0x" + value.hex())
            pc += size
        else:
            opname = names.get(op, "dup" + str(op - 0x7f) if 0x80 <= op <= 0x8f
                               else "swap" + str(op - 0x8f) if 0x90 <= op <= 0x9f
                               else "log" + str(op - 0xa0) if 0xa0 <= op <= 0xa4
                               else "op_" + format(op, "02x"))
            instructions.append({"pc": start, "op": opname, "next": pc})
            if op in names and (op >= 0x54 or op in (0x20,)):
                effects.append({"pc": start, "op": opname})
    by_pc = {x["pc"]: x for x in instructions}
    destinations = {x["pc"] for x in instructions if x["op"] == "jumpdest"}
    terminal = {"stop", "return", "revert", "selfdestruct"}
    starts = {0} | destinations
    for ins in instructions:
        if ins["op"] in terminal or ins["op"] in ("jump", "jumpi"):
            if ins["next"] in by_pc:
                starts.add(ins["next"])
    ordered_starts = sorted(x for x in starts if x in by_pc)
    instruction_index = {x["pc"]: index for index, x in enumerate(instructions)}
    block_for = {}
    block_members = {}
    blocks = []
    for index, start in enumerate(ordered_starts):
        first = instruction_index[start]
        after = instruction_index[ordered_starts[index + 1]] if index + 1 < len(ordered_starts) else len(instructions)
        members = instructions[first:after]
        if not members:
            continue
        block = {"id": "pc:" + str(start), "start": start, "end": members[-1]["next"],
                 "instructions": len(members), "terminator": members[-1]["op"]}
        blocks.append(block)
        block_members[block["id"]] = members
        for member in members:
            block_for[member["pc"]] = block["id"]
    edges = []
    unknown_jumps = []
    for block in blocks:
        members = block_members[block["id"]]
        last = members[-1]
        previous = members[-2] if len(members) > 1 else None
        target = None
        if previous and previous["op"].startswith("push"):
            try:
                target = int(previous["argument"], 16)
            except (KeyError, ValueError):
                target = None
        if last["op"] in ("jump", "jumpi"):
            if target in destinations:
                edges.append({"source": block["id"], "target": block_for[target], "kind": "jump_true" if last["op"] == "jumpi" else "jump"})
            else:
                unknown_jumps.append({"block": block["id"], "pc": last["pc"], "kind": "dynamic_jump"})
            if last["op"] == "jumpi" and last["next"] in block_for:
                edges.append({"source": block["id"], "target": block_for[last["next"]], "kind": "jump_false"})
        elif last["op"] not in terminal and last["next"] in block_for:
            edges.append({"source": block["id"], "target": block_for[last["next"]], "kind": "fallthrough"})
    return {"length": len(data), "effects": effects[:4096], "selectors": sorted(selectors)[:4096],
            "blocks": blocks[:4096], "edges": edges[:8192], "unknown_jumps": unknown_jumps[:4096],
            "instruction_count": len(instructions), "truncated": steps >= cap}


def analyze(contexts, compiler_output, prefix, limit=100_000):
    """Return bounded deep-security views for one compiler build-info unit."""
    location_by_object = {}
    contracts = {}
    functions = {}
    variables = {}
    variable_owner = {}
    state_ids = set()
    function_owner = {}

    def collect(node, contract=None, function=None):
        if not isinstance(node, dict):
            return
        typ = node.get("nodeType")
        ident = node.get("id")
        current_contract, current_function = contract, function
        if typ == "ContractDefinition" and type(ident) is int:
            current_contract = ident
            contracts[ident] = {
                "id": prefix + str(ident), "name": node.get("name") or "",
                "linearized": [x for x in node.get("linearizedBaseContracts", []) if type(x) is int],
                "kind": node.get("contractKind"), "node": node,
            }
        if typ in ("FunctionDefinition", "ModifierDefinition") and type(ident) is int:
            current_function = ident
            params = node.get("parameters", {}).get("parameters", [])
            functions[ident] = {
                "id": prefix + str(ident), "name": node.get("name") or node.get("kind") or typ,
                "kind": node.get("kind") or typ, "visibility": node.get("visibility"),
                "contract": current_contract, "parameters": [x.get("id") for x in params if type(x.get("id")) is int],
                "parameter_types": [_numeric_type(x) for x in params], "node": node,
                "selector": node.get("functionSelector"),
            }
            function_owner[ident] = current_contract
        if typ == "VariableDeclaration" and type(ident) is int:
            variables[ident] = node
            variable_owner[ident] = current_function
            if node.get("stateVariable"):
                state_ids.add(ident)
        for child in _all_children(node):
            collect(child, current_contract, current_function)

    for ast, locate in contexts:
        for item in _walk(ast):
            location_by_object[id(item)] = locate(item)
        collect(ast)

    def loc(node):
        return location_by_object.get(id(node), {}) or {}

    storage_accesses = []
    numeric_operations = []
    rounding_operations = []
    boundary_recipes = []
    dispatch = []
    assembly_effects = []
    function_features = defaultdict(lambda: {
        "reads": set(), "writes": set(), "paths_read": set(), "paths_written": set(),
        "guards": set(), "parameter_refs": set(), "sensitive_refs": set(),
        "rounding": [], "numeric": [], "external_calls": [], "creates": [], "loops": 0,
    })
    seen_access = set()

    def add_access(node, owner, mode):
        path = _access_path(node, variables)
        if not path or path[0] not in state_ids:
            return
        root, components = path
        row = {"id": "storage-path:" + digest(dumps([prefix, owner, root, components, mode, loc(node)]).encode())[:32],
               "root": prefix + str(root), "root_name": variables[root].get("name") or "",
               "components": list(components), "access_path": ".".join(components), "mode": mode,
               "function": prefix + str(owner) if owner is not None else None,
               "alias_class": prefix + str(root) + ":" + "/".join(components), **loc(node)}
        identity = _location_key(row) + (row["access_path"], mode)
        if identity not in seen_access and len(storage_accesses) < limit:
            seen_access.add(identity)
            storage_accesses.append(row)
        feature = function_features[owner]
        (feature["writes"] if mode in ("write", "read_write") else feature["reads"]).add(root)
        (feature["paths_written"] if mode in ("write", "read_write") else feature["paths_read"]).add(row["access_path"])

    def numeric(node, owner, loop_depth):
        typ = node.get("nodeType")
        row = None
        if typ == "BinaryOperation" and node.get("operator") in ("+", "-", "*", "/", "%", "**", "<<", ">>"):
            op = node.get("operator")
            left, right = node.get("leftExpression"), node.get("rightExpression")
            row = {"kind": "binary_numeric", "operator": op, "left": _shape(left), "right": _shape(right),
                   "right_literal": _literal(right), "type": _numeric_type(node), "loop_depth": loop_depth}
        elif typ == "FunctionCall" and node.get("kind") == "typeConversion":
            row = {"kind": "type_conversion", "operation": _shape(node.get("expression")),
                   "arguments": [_shape(x) for x in node.get("arguments", [])[:2]],
                   "type": _numeric_type(node), "loop_depth": loop_depth}
        elif typ == "FunctionCall":
            name = _call_name(node)
            if ROUND_RE.search(name):
                row = {"kind": "rounding_call", "operation": name, "direction": _direction(name),
                       "arguments": [_shape(x) for x in node.get("arguments", [])[:8]],
                       "argument_literals": [_literal(x) for x in node.get("arguments", [])[:8]],
                       "type": _numeric_type(node), "loop_depth": loop_depth}
        if row is None:
            return
        row.update({"id": "numeric:" + digest(dumps([prefix, owner, node.get("id"), row]).encode())[:32],
                    "function": prefix + str(owner) if owner is not None else None, **loc(node)})
        if len(numeric_operations) < limit:
            numeric_operations.append(row)
            function_features[owner]["numeric"].append(row["id"])
        integer_division = (row["kind"] == "binary_numeric" and row.get("operator") == "/"
                            and bool(re.match(r"^(?:uint|int)(?:[0-9]+)?(?:$|\s)", row.get("type") or "")))
        if integer_division:
            row["direction"] = "toward_zero"
            row["operation"] = "native_integer_division"
        if (row["kind"] == "rounding_call" or integer_division) and len(rounding_operations) < limit:
            rounding_operations.append(row)
            function_features[owner]["rounding"].append(row)
        divisor = row.get("right_literal") if row.get("operator") in ("/", "%") else None
        if type(divisor) is int and 1 < divisor <= 2**128:
            values = sorted({0, 1, divisor - 1, divisor, divisor + 1, 2 * divisor - 1, 2 * divisor, 2 * divisor + 1})
            boundary_recipes.append({"numeric": row["id"], "kind": "exact_divisor_boundaries", "values": values,
                                     "repeat_counts": [1, 2, 8, 32, 64], "purpose": "exercise truncation and accumulated drift"})
        elif row["kind"] == "rounding_call" or integer_division:
            boundary_recipes.append({"numeric": row["id"], "kind": "denominator_relative_boundaries",
                                     "recipes": ["q*d-1", "q*d", "q*d+1", "minimum_nonzero", "near_zero_liquidity", "high_imbalance"],
                                     "repeat_counts": [1, 2, 8, 32, 64], "purpose": "exercise rounding direction and repeated bias"})

    def scan(node, owner, mode="read", controls=(), loop_depth=0):
        if not isinstance(node, dict):
            return
        typ = node.get("nodeType")
        numeric(node, owner, loop_depth)
        if typ in ("Identifier", "IdentifierPath", "MemberAccess", "IndexAccess"):
            add_access(node, owner, mode)
        if typ == "InlineAssembly":
            ast = node.get("AST") or node.get("ast") or {}
            found = False
            for item in _walk(ast):
                if item.get("nodeType") == "YulFunctionCall":
                    name_node = item.get("functionName", {})
                    name = name_node.get("name") if isinstance(name_node, dict) else None
                    if name in ("sload", "sstore", "tload", "tstore", "call", "delegatecall", "staticcall", "create", "create2", "selfdestruct", "keccak256", "return", "revert"):
                        found = True
                        assembly_effects.append({"function": prefix + str(owner) if owner is not None else None,
                                                 "kind": "yul_" + name, "arguments": [_shape(x) for x in item.get("arguments", [])[:8]], **loc(node)})
            if not found:
                assembly_effects.append({"function": prefix + str(owner) if owner is not None else None,
                                         "kind": "unresolved_inline_assembly", **loc(node)})
        if typ == "Assignment":
            scan(node.get("rightHandSide"), owner, "read", controls, loop_depth)
            scan(node.get("leftHandSide"), owner, "write" if node.get("operator") == "=" else "read_write", controls, loop_depth)
            return
        if typ == "UnaryOperation" and node.get("operator") in ("++", "--", "delete"):
            scan(node.get("subExpression"), owner, "write" if node.get("operator") == "delete" else "read_write", controls, loop_depth)
            return
        if typ in ("IfStatement", "Conditional"):
            condition = node.get("condition")
            refs = _refs(condition)
            function_features[owner]["guards"].update(refs)
            scan(condition, owner, "read", controls, loop_depth)
            scan(node.get("trueBody") or node.get("trueExpression"), owner, "read", controls + (node.get("id"),), loop_depth)
            scan(node.get("falseBody") or node.get("falseExpression"), owner, "read", controls + (node.get("id"),), loop_depth)
            return
        if typ in ("ForStatement", "WhileStatement", "DoWhileStatement"):
            function_features[owner]["loops"] += 1
            condition = node.get("condition")
            function_features[owner]["guards"].update(_refs(condition))
            for key in ("initializationExpression", "condition", "body", "loopExpression"):
                scan(node.get(key), owner, "read", controls + (node.get("id"),), loop_depth + 1)
            return
        if typ == "FunctionCall":
            name = _call_name(node)
            target = _call_target(node)
            args = node.get("arguments", [])
            refs = set().union(*(_refs(x) for x in args)) if args else set()
            base = _call_base(node.get("expression", {}))
            receiver = base.get("expression") if base.get("nodeType") == "MemberAccess" else None
            receiver_refs = _refs(receiver)
            if name in ("require", "assert"):
                function_features[owner]["guards"].update(_refs(args[0]) if args else set())
            if name in EXTERNAL_MEMBERS or (base.get("nodeType") == "MemberAccess" and target not in functions):
                call = {"name": name or "external", "refs": sorted(refs), "receiver_refs": sorted(receiver_refs),
                        "callsite": prefix + "call:" + str(node.get("id")), **loc(node)}
                function_features[owner]["external_calls"].append(call)
                if name in ASSET_MEMBERS:
                    function_features[owner]["sensitive_refs"].update(refs | receiver_refs)
            if base.get("nodeType") == "NewExpression" or name.casefold().startswith(("deploy", "create")):
                function_features[owner]["creates"].append({"name": name or "new", "refs": sorted(refs), **loc(node)})
                function_features[owner]["sensitive_refs"].update(refs)
            # Compiler resolution first, then receiver-type/name candidates.
            if target in functions:
                dispatch.append({"callsite": prefix + "call:" + str(node.get("id")), "function": prefix + str(owner),
                                 "kind": "compiler_exact", "targets": [functions[target]["id"]], "complete": True, **loc(node)})
            elif base.get("nodeType") == "MemberAccess":
                receiver_type = _numeric_type(receiver)
                contract_match = re.search(r"contract\s+([A-Za-z_][A-Za-z0-9_]*)", receiver_type)
                allowed_contracts = set()
                if contract_match:
                    for cid, contract in contracts.items():
                        if contract["name"] == contract_match.group(1):
                            allowed_contracts.update(contract["linearized"] or [cid])
                candidates = [fn["id"] for fn in functions.values()
                              if fn["name"] == name and len(fn["parameters"]) == len(args)
                              and (not allowed_contracts or fn["contract"] in allowed_contracts)]
                dispatch.append({"callsite": prefix + "call:" + str(node.get("id")), "function": prefix + str(owner),
                                 "kind": "type_directed" if allowed_contracts else "name_arity_conservative",
                                 "receiver_type": receiver_type, "targets": sorted(candidates)[:128],
                                 "complete": bool(allowed_contracts and candidates), **loc(node)})
        for child in _all_children(node):
            scan(child, owner, mode, controls, loop_depth)

    for fid, fn in sorted(functions.items()):
        params = set(fn["parameters"])
        function_features[fid]["parameter_refs"].update(params)
        scan(fn["node"].get("body"), fid)

    # Possible storage aliases. Different literal mapping indices are proven
    # disjoint at this access depth; all dynamic indices remain may-aliases.
    alias_pairs = []
    grouped = defaultdict(list)
    for row in storage_accesses:
        grouped[row["root"]].append(row)
    for root, rows in grouped.items():
        unique = {x["access_path"]: x for x in rows}
        paths = sorted(unique)
        for i, left in enumerate(paths):
            for right in paths[i + 1:]:
                a, b = left.split("."), right.split(".")
                relation = "may_alias"
                for x, y in zip(a, b):
                    if x.startswith("index:literal:") and y.startswith("index:literal:") and x != y:
                        relation = "disjoint_literal_indices"
                        break
                    if x.startswith("field:") and y.startswith("field:") and x != y:
                        relation = "disjoint_struct_fields"
                        break
                alias_pairs.append({"root": root, "left": left, "right": right, "relation": relation})
                if len(alias_pairs) >= limit:
                    break

    obligations = []
    transitions = []
    for fid, fn in sorted(functions.items()):
        feature = function_features[fid]
        params = set(fn["parameters"])
        guarded = params & feature["guards"]
        sensitive = params & feature["sensitive_refs"]
        rounding = feature["rounding"]
        transition = {
            "function": fn["id"], "name": fn["name"], "contract": prefix + str(fn["contract"]) if fn["contract"] is not None else None,
            "visibility": fn["visibility"], "reads": sorted(prefix + str(x) for x in feature["reads"]),
            "writes": sorted(prefix + str(x) for x in feature["writes"]),
            "paths_read": sorted(feature["paths_read"]), "paths_written": sorted(feature["paths_written"]),
            "external_calls": feature["external_calls"], "loops": feature["loops"],
            "numeric_operations": feature["numeric"], "rounding_directions": sorted({x["direction"] for x in rounding}),
        }
        transitions.append(transition)
        if rounding and (feature["writes"] or feature["external_calls"]):
            obligations.append(_obligation("derived_state_consistency", fn["id"], 5,
                "Recompute every stored or externally settled derived value from post-operation canonical balances/state and compare it with the cached value across rounding boundaries.",
                {"rounding": [x["id"] for x in rounding], "writes": transition["paths_written"]}))
        if rounding and (feature["loops"] or fn["visibility"] in ("public", "external")):
            obligations.append(_obligation("repeated_precision_amplification", fn["id"], 5,
                "Repeat the smallest lossy transition at low-liquidity and highly imbalanced states; measure monotonic drift after each iteration and after reversal.",
                {"rounding": [x["id"] for x in rounding], "repeat_counts": [2, 8, 32, 64]}))
        if sensitive - guarded and fn["visibility"] in ("public", "external"):
            obligations.append(_obligation("incomplete_input_binding", fn["id"], 5,
                "Vary each caller-controlled identity component independently while holding the market/asset domain fixed; reject any alternate counterparty that can cause an asset commitment.",
                {"unguarded_parameters": sorted(prefix + str(x) for x in sensitive - guarded),
                 "guarded_parameters": sorted(prefix + str(x) for x in guarded)}))
        if feature["creates"] and feature["external_calls"] and fn["visibility"] in ("public", "external"):
            obligations.append(_obligation("attacker_created_counterparty_composition", fn["id"], 5,
                "Compose permissionless creation with the later asset-bearing call using a fresh actor-created counterparty; verify complete identity binding and value limits.",
                {"creates": feature["creates"], "calls": feature["external_calls"][:16]}))

    # Cross-transition producer/consumer graph and short semantic cycles.
    writers = defaultdict(list)
    readers = defaultdict(list)
    for row in transitions:
        for state in row["writes"]:
            writers[state].append(row["function"])
        for state in row["reads"]:
            readers[state].append(row["function"])
    transition_edges = []
    for state in sorted(set(writers) | set(readers)):
        for writer in writers[state]:
            for reader in readers[state]:
                transition_edges.append({"source": writer, "target": reader, "state": state,
                                         "kind": "write_then_read", "self_cycle": writer == reader})
    for edge in transition_edges:
        if edge["self_cycle"]:
            obligations.append(_obligation("repeatable_state_cycle", edge["source"], 4,
                "Execute and reverse this state transition repeatedly; compare canonical assets, liabilities, cached values and claimable amounts after each cycle.", edge))

    # Round-trip candidates are derived from inverse lifecycle verbs, not from
    # protocol-specific names or known incidents.
    by_contract = defaultdict(list)
    for fn in functions.values():
        if fn["visibility"] in ("public", "external"):
            by_contract[fn["contract"]].append(fn)
    for cid, rows in by_contract.items():
        for left in rows:
            folded = left["name"].casefold()
            for a, b in INVERSE_VERBS.items():
                if a in folded:
                    for right in rows:
                        if b in right["name"].casefold() and left["id"] != right["id"]:
                            obligations.append(_obligation("roundtrip_value_nonincrease", left["id"], 5,
                                "Execute the forward and inverse operations with adjacent boundary amounts; the actor's net realizable value must not increase after fees, debt and locked claims.",
                                {"forward": left["id"], "inverse": right["id"], "contract": prefix + str(cid)}))
                    break

    # Storage layout and proxy compatibility.
    layouts = []
    bytecode = []
    for path, contracts_out in sorted(compiler_output.get("output", {}).get("contracts", {}).items()):
        for name, artifact in sorted(contracts_out.items()):
            rows = []
            for item in artifact.get("storageLayout", {}).get("storage", [])[:limit]:
                rows.append({"path": path, "contract": name, "slot": str(item.get("slot")), "offset": item.get("offset"),
                             "label": item.get("label"), "type": item.get("type"), "ast_id": item.get("astId")})
            layouts.extend(rows)
            evm = artifact.get("evm", {})
            code = evm.get("deployedBytecode", {}).get("object")
            decoded = _disassemble(code)
            bytecode.append({"path": path, "contract": name, **decoded})
    collisions = []
    by_slot = defaultdict(list)
    for row in layouts:
        by_slot[(row["slot"], row["offset"])].append(row)
    for slot, rows in by_slot.items():
        for i, left in enumerate(rows):
            for right in rows[i + 1:]:
                if left["contract"] == right["contract"]:
                    continue
                compatible = left["type"] == right["type"] and left["label"] == right["label"]
                if not compatible:
                    collisions.append({"slot": slot[0], "offset": slot[1], "left": left, "right": right,
                                       "kind": "possible_proxy_storage_collision"})
    proxy_surfaces = []
    for cid, contract in contracts.items():
        member_functions = [x for x in functions.values() if x["contract"] == cid]
        has_fallback = any(x["kind"] in ("fallback", "receive") or x["name"] in ("fallback", "receive") for x in member_functions)
        delegates = [x for x in assembly_effects if x.get("function") in {f["id"] for f in member_functions} and x["kind"] == "yul_delegatecall"]
        delegates += [d for d in dispatch if d.get("function") in {f["id"] for f in member_functions} and any("delegatecall" in str(t) for t in d.get("targets", []))]
        impl_vars = [prefix + str(vid) for vid in state_ids if variable_owner.get(vid) is None and re.search(r"impl|implementation|beacon|admin", variables[vid].get("name", ""), re.I)]
        if has_fallback or delegates or impl_vars:
            proxy_surfaces.append({"contract": contract["id"], "name": contract["name"], "fallback": has_fallback,
                                   "delegate_effects": delegates[:64], "implementation_state": impl_vars,
                                   "storage_collision_count": len(collisions),
                                   "obligation": "Resolve runtime implementation, initialization authority and storage compatibility at the pinned deployment."})

    directions = defaultdict(set)
    for row in rounding_operations:
        directions[row["operation"].casefold().replace("up", "").replace("down", "").replace("ceil", "").replace("floor", "")].add(row["direction"])
    for family, values in directions.items():
        if len(values) > 1:
            obligations.append(_obligation("alternative_rounding_path_consistency", family, 5,
                "Enumerate every settlement and accounting path around this numeric family; compare rounding direction, cached-state updates and realized value at identical boundaries.",
                {"numeric_family": family, "directions": sorted(values)}))

    # Deterministic deduplication keeps distinct evidence while removing repeats.
    unique_obligations = {row["id"]: row for row in obligations}
    entrypoints = [{"function": fn["id"], "name": fn["name"], "kind": fn["kind"],
                    "contract": prefix + str(fn["contract"]) if fn["contract"] is not None else None,
                    "contract_name": contracts.get(fn["contract"], {}).get("name"),
                    "visibility": fn["visibility"], "selector": fn["selector"],
                    "parameter_ids": [prefix + str(x) for x in fn["parameters"]],
                    "parameter_types": fn["parameter_types"], **loc(fn["node"])}
                   for fn in functions.values() if fn["visibility"] in ("public", "external")]
    return {
        "storage_paths": storage_accesses[:limit], "storage_aliases": alias_pairs[:limit],
        "dispatch_targets": dispatch[:limit], "assembly_effects": assembly_effects[:limit],
        "numeric_operations": numeric_operations[:limit], "rounding_operations": rounding_operations[:limit],
        "boundary_recipes": boundary_recipes[:limit], "semantic_obligations": sorted(unique_obligations.values(), key=lambda x: (-x["priority"], x["id"]))[:limit],
        "state_transitions": transitions[:limit], "transition_edges": transition_edges[:limit],
        "storage_layouts": layouts[:limit], "storage_collisions": collisions[:limit],
        "proxy_surfaces": proxy_surfaces[:limit], "bytecode_semantics": bytecode[:limit],
        "deep_entrypoints": entrypoints[:limit],
        "limitations": [
            "Field paths and aliases are compiler-AST may-relations; dynamic indices conservatively alias.",
            "Type-directed dispatch is complete only when compiler receiver types and matching declarations are available.",
            "Numeric obligations generate exact boundary recipes but do not solve path predicates or replace execution.",
            "Bytecode decoding identifies effects/selectors without reconstructing a sound stack or decompiler IR.",
            "Composite-identity and state-machine records are investigation obligations, not vulnerability verdicts.",
        ],
    }


def _obligation(kind, target, priority, question, evidence):
    ident = "obligation:" + digest(dumps([kind, target, evidence]).encode())[:32]
    return {"id": ident, "kind": kind, "target": target, "priority": priority, "question": question,
            "evidence": evidence, "authority": "deterministic investigation obligation; execution and controls required"}
