"""V11 deep semantic, CFG and execution-scaling regression tests."""
from __future__ import annotations

from aarsa.cfg_advanced import analyze as analyze_cfg
from aarsa.deep_security import analyze as analyze_deep
from aarsa.exploit_synthesis import seed_population
from aarsa.interprocedural_dataflow import analyze as analyze_flow
from aarsa.security_scale import _execution_frontier, _harness


def n(typ, ident, **fields):
    return {"nodeType": typ, "id": ident, "src": f"{ident}:1:0", **fields}


def params(ident, rows):
    return n("ParameterList", ident, parameters=rows)


def deep_ast():
    balances = n("VariableDeclaration", 2, name="balances", stateVariable=True,
                 typeDescriptions={"typeString": "mapping(uint256 => uint256)"})
    cached = n("VariableDeclaration", 3, name="cached", stateVariable=True,
               typeDescriptions={"typeString": "uint256"})
    key = n("VariableDeclaration", 11, name="key", typeDescriptions={"typeString": "uint256"})
    counterparty = n("VariableDeclaration", 12, name="counterparty", typeDescriptions={"typeString": "address"})
    amount = n("VariableDeclaration", 13, name="amount", typeDescriptions={"typeString": "uint256"})
    rounded = n("FunctionCall", 21, kind="functionCall",
                expression=n("Identifier", 22, name="mulDivDown"),
                arguments=[n("Identifier", 23, referencedDeclaration=13), n("Literal", 24, value="1000")],
                typeDescriptions={"typeString": "uint256"})
    write = n("Assignment", 25, operator="=",
              leftHandSide=n("IndexAccess", 26,
                             baseExpression=n("Identifier", 27, referencedDeclaration=2),
                             indexExpression=n("Identifier", 28, referencedDeclaration=11)),
              rightHandSide=rounded)
    transfer = n("FunctionCall", 29, kind="functionCall",
                 expression=n("MemberAccess", 30, memberName="transfer",
                              expression=n("Identifier", 31, referencedDeclaration=12,
                                           typeDescriptions={"typeString": "address"})),
                 arguments=[n("Identifier", 32, referencedDeclaration=13)])
    create = n("FunctionCall", 33, kind="functionCall", expression=n("NewExpression", 34), arguments=[])
    loop = n("ForStatement", 35, condition=n("Literal", 36, value="1"),
             body=n("Block", 37, statements=[n("ExpressionStatement", 38, expression=write)]))
    operate = n("FunctionDefinition", 10, name="operate", visibility="external", kind="function",
                parameters=params(14, [key, counterparty, amount]), returnParameters=params(15, []), modifiers=[],
                body=n("Block", 16, statements=[n("ExpressionStatement", 39, expression=create), loop,
                                                n("ExpressionStatement", 40, expression=transfer)]))
    literal_one = n("Assignment", 41, operator="=",
                    leftHandSide=n("IndexAccess", 42, baseExpression=n("Identifier", 43, referencedDeclaration=2),
                                   indexExpression=n("Literal", 44, value="1")),
                    rightHandSide=n("Literal", 45, value="1"))
    literal_two = n("Assignment", 46, operator="=",
                    leftHandSide=n("IndexAccess", 47, baseExpression=n("Identifier", 48, referencedDeclaration=2),
                                   indexExpression=n("Literal", 49, value="2")),
                    rightHandSide=n("Literal", 50, value="2"))
    touch = n("FunctionDefinition", 51, name="touch", visibility="external", kind="function",
              parameters=params(52, []), returnParameters=params(53, []), modifiers=[],
              body=n("Block", 54, statements=[n("ExpressionStatement", 55, expression=literal_one),
                                               n("ExpressionStatement", 56, expression=literal_two)]))
    deposit = n("FunctionDefinition", 60, name="deposit", visibility="external", kind="function",
                parameters=params(61, []), returnParameters=params(62, []), modifiers=[], body=n("Block", 63, statements=[]))
    withdraw = n("FunctionDefinition", 64, name="withdraw", visibility="external", kind="function",
                 parameters=params(65, []), returnParameters=params(66, []), modifiers=[], body=n("Block", 67, statements=[]))
    assembly = n("InlineAssembly", 70, AST={"nodeType": "YulBlock", "statements": [
        {"nodeType": "YulFunctionCall", "functionName": {"name": "sstore"}, "arguments": []},
        {"nodeType": "YulFunctionCall", "functionName": {"name": "delegatecall"}, "arguments": []},
    ]})
    fallback = n("FunctionDefinition", 71, name="", kind="fallback", visibility="external",
                 parameters=params(72, []), returnParameters=params(73, []), modifiers=[],
                 body=n("Block", 74, statements=[assembly]))
    contract = n("ContractDefinition", 100, name="System", contractKind="contract",
                 linearizedBaseContracts=[100], nodes=[balances, cached, operate, touch, deposit, withdraw, fallback])
    return n("SourceUnit", 1, nodes=[contract])


def locate(node):
    return {"path": "System.sol", "line": node.get("id", 0), "source_sha": "a" * 64,
            "byte_offset": node.get("id", 0)}


def compiler_output():
    return {"output": {"contracts": {"System.sol": {
        "System": {"storageLayout": {"storage": [
            {"slot": "0", "offset": 0, "label": "balances", "type": "t_mapping", "astId": 2},
        ]}, "evm": {"deployedBytecode": {"object": "63deadbeef5455f4"}}},
        "Other": {"storageLayout": {"storage": [
            {"slot": "0", "offset": 0, "label": "owner", "type": "t_address", "astId": 200},
        ]}, "evm": {"deployedBytecode": {"object": ""}}},
    }}}}


def test_field_sensitive_interprocedural_storage_paths():
    flow = analyze_flow([(deep_ast(), locate)], "u:")
    paths = [x for x in flow["nodes"] if x["kind"] == "storage_path"]
    literal_paths = {tuple(map(tuple, x["components"])): x["id"] for x in paths}
    assert (("literal", "1"),) in literal_paths
    assert (("literal", "2"),) in literal_paths
    assert literal_paths[(("literal", "1"),)] != literal_paths[(("literal", "2"),)]
    targets = {x["target"] for x in flow["edges"] if x["kind"] == "assignment"}
    assert literal_paths[(("literal", "1"),)] in targets
    assert literal_paths[(("literal", "2"),)] in targets


def test_deep_semantics_generalize_numeric_identity_composition_and_evm_effects():
    result = analyze_deep([(deep_ast(), locate)], compiler_output(), "u:")
    relations = {x["relation"] for x in result["storage_aliases"]}
    assert "disjoint_literal_indices" in relations
    assert "may_alias" in relations
    kinds = {x["kind"] for x in result["semantic_obligations"]}
    assert {"derived_state_consistency", "repeated_precision_amplification", "incomplete_input_binding",
            "attacker_created_counterparty_composition", "roundtrip_value_nonincrease"} <= kinds
    assert {x["kind"] for x in result["assembly_effects"]} >= {"yul_sstore", "yul_delegatecall"}
    assert any(x["kind"] == "possible_proxy_storage_collision" for x in result["storage_collisions"])
    code = next(x for x in result["bytecode_semantics"] if x["contract"] == "System")
    assert "0xdeadbeef" in code["selectors"]
    assert {x["op"] for x in code["effects"]} >= {"sload", "sstore", "delegatecall"}


def test_dominators_postdominators_control_dependencies_and_loops():
    function = "f"
    nodes = [{"id": x, "function": function, "kind": kind} for x, kind in
             [("e", "entry"), ("b", "IfStatement"), ("t", "ExpressionStatement"),
              ("j", "WhileStatement"), ("l", "ExpressionStatement"), ("x", "exit")]]
    edges = [
        {"source": "e", "target": "b", "function": function, "kind": "next"},
        {"source": "b", "target": "t", "function": function, "kind": "true"},
        {"source": "b", "target": "j", "function": function, "kind": "false"},
        {"source": "t", "target": "j", "function": function, "kind": "next"},
        {"source": "j", "target": "l", "function": function, "kind": "loop_true"},
        {"source": "l", "target": "j", "function": function, "kind": "next"},
        {"source": "j", "target": "x", "function": function, "kind": "loop_false"},
    ]
    result = analyze_cfg(nodes, edges)
    row = next(x for x in result["dominators"] if x["node"] == "t")
    assert row["immediate_dominator"] == "b"
    assert row["immediate_postdominator"] == "j"
    assert any(x["controller"] == "b" and x["dependent"] == "t" for x in result["control_dependencies"])
    assert any(x["header"] == "j" and {"j", "l"} <= set(x["members"]) for x in result["loops"])


def test_advanced_obligations_seed_diverse_exploit_families_and_feedback():
    graph = {"semantic_obligations": [
        {"id": "o1", "kind": "repeated_precision_amplification", "target": "f", "priority": 5, "evidence": {}},
        {"id": "o2", "kind": "incomplete_input_binding", "target": "g", "priority": 5, "evidence": {}},
    ], "storage_collisions": [{"left": {"contract": "Proxy"}, "right": {"contract": "Logic"}}]}
    population = seed_population(graph)
    assert {x["family"] for x in population} == {
        "precision_drift_amplification", "composite_identity_substitution", "proxy_storage_corruption"}
    candidates = {x["id"]: x for x in population}
    frontier = _execution_frontier({"exploit_candidates": population}, [{
        "candidate": population[0]["id"], "status": "counterexample_candidate", "state_fingerprint": "state-a",
        "replay_of": "prior",
    }])
    observed = next(x for x in frontier if x["id"] == population[0]["id"])
    assert observed["execution_feedback"]["observations"] == 1
    assert observed["execution_feedback"]["distinct_outcomes"] == {"legacy_unclassified": 1}
    assert observed["execution_feedback"]["state_regions"] == 0
    assert observed["execution_feedback"]["positive"] == 0
    assert observed["pareto"] == candidates[observed["id"]]["pareto"]



def test_foundry_harness_has_positive_control_and_snapshot_isolation():
    candidate = seed_population({"semantic_obligations": [
        {"id": "o", "kind": "roundtrip_value_nonincrease", "target": "f", "priority": 5, "evidence": {}}
    ]})[0]
    step = {"target": "0x0000000000000000000000000000000000000010",
            "actor": "0x0000000000000000000000000000000000000020", "calldata": "0x12345678", "value": 0}
    _, source = _harness(candidate, {"positive": [step], "negative": [step]})
    assert "_positive" in source and "_negative" in source
    assert "snapshot" in source and "revertTo" in source
    assert "positiveGain" in source and "negativeGain" in source
    assert 'hex"12345678"' in source and source.count("candidate call reverted") == 2
