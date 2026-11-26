"""V10 interprocedural data-flow, exploit synthesis and scaling tests."""
from __future__ import annotations

from aarsa.exploit_synthesis import pareto_frontier, synthesize
from aarsa.interprocedural_dataflow import analyze


def n(typ, ident, **fields):
    return {"nodeType": typ, "id": ident, "src": f"{ident}:1:0", **fields}


def interprocedural_ast():
    state = n("VariableDeclaration", 2, name="stored", stateVariable=True)
    entry_param = n("VariableDeclaration", 4, name="userValue")
    helper_param = n("VariableDeclaration", 7, name="value")
    helper_return = n("Return", 9, expression=n("Identifier", 10, name="value", referencedDeclaration=7))
    helper = n(
        "FunctionDefinition", 6, name="normalize", visibility="internal",
        parameters={"nodeType": "ParameterList", "id": 61, "src": "61:1:0", "parameters": [helper_param]},
        returnParameters={"nodeType": "ParameterList", "id": 62, "src": "62:1:0", "parameters": []},
        body=n("Block", 8, statements=[helper_return]), modifiers=[],
    )
    call = n(
        "FunctionCall", 12, kind="functionCall",
        expression=n("Identifier", 13, name="normalize", referencedDeclaration=6),
        arguments=[n("Identifier", 14, name="userValue", referencedDeclaration=4)],
    )
    assign = n(
        "Assignment", 11, operator="=",
        leftHandSide=n("Identifier", 15, name="stored", referencedDeclaration=2),
        rightHandSide=call,
    )
    entry = n(
        "FunctionDefinition", 3, name="set", visibility="external",
        parameters={"nodeType": "ParameterList", "id": 31, "src": "31:1:0", "parameters": [entry_param]},
        returnParameters={"nodeType": "ParameterList", "id": 32, "src": "32:1:0", "parameters": []},
        body=n("Block", 5, statements=[n("ExpressionStatement", 16, expression=assign)]), modifiers=[],
    )
    return n("SourceUnit", 1, nodes=[n("ContractDefinition", 20, name="Flow", nodes=[state, helper, entry])])


def test_call_return_aware_interprocedural_flow():
    flow = analyze([(interprocedural_ast(), lambda node: {"path": "Flow.sol", "line": node["id"]})], "u:")
    assert flow["complete"]
    fact = next(x for x in flow["facts"] if x["source"] == "u:4" and x["sink_kind"] == "state_write")
    path = next(x for x in flow["paths"] if x["sink"] == fact["sink"] and x["source"] == "u:4")
    kinds = [x["kind"] for x in path["edges"]]
    assert "actual_to_formal" in kinds
    assert "function_return" in kinds
    assert "return_to_callsite" in kinds
    assert kinds[-1] == "write_value"
    assert flow["calls"][0]["caller"] == "u:3" and flow["calls"][0]["callee"] == "u:6"


def test_context_matching_prevents_cross_call_return_pollution():
    ast = interprocedural_ast()
    # Add a second external entry with a distinct parameter and callsite.
    other_param = n("VariableDeclaration", 24, name="other")
    other_call = n("FunctionCall", 25, kind="functionCall",
                   expression=n("Identifier", 26, name="normalize", referencedDeclaration=6),
                   arguments=[n("Identifier", 27, name="other", referencedDeclaration=24)])
    other = n("FunctionDefinition", 23, name="read", visibility="external",
              parameters={"nodeType": "ParameterList", "id": 231, "src": "231:1:0", "parameters": [other_param]},
              returnParameters={"nodeType": "ParameterList", "id": 232, "src": "232:1:0", "parameters": []},
              body=n("Block", 28, statements=[n("ExpressionStatement", 29, expression=other_call)]), modifiers=[])
    ast["nodes"][0]["nodes"].append(other)
    flow = analyze([(ast, lambda node: {"path": "Flow.sol", "line": node["id"]})], "u:")
    state_sources = {x["source"] for x in flow["facts"] if x["sink_kind"] == "state_write"}
    assert "u:4" in state_sources
    assert "u:24" not in state_sources


def test_evidence_aware_exploit_population_and_rsa_lanes():
    graph = {
        "security_surfaces": [{"kind": "interaction_before_state_write", "function": "f", "interaction": {"path": "V.sol"}}],
        "dataflow_paths": [{
            "source": "p", "source_kind": "external_parameter", "sink": "w",
            "sink_kind": "state_write", "function": "f", "edges": [{"kind": "assignment"}],
        }],
    }
    plan = synthesize(graph, width=10, parents=2, rounds=2, seed=7)
    families = {x["family"] for x in plan["population"]}
    assert {"reentrant_state_observation", "attacker_influenced_state"} <= families
    assert plan["lanes"] and all("exact command" in x["evidence_contract"] for x in plan["lanes"])
    assert plan["generated_children"]
    assert all(x["authority"].startswith("unexecuted") for x in plan["generated_children"])
    assert "Pareto" in plan["selection"]


def test_pareto_frontier_preserves_mechanism_diversity():
    weak = {"id": "a", "family": "A", "priority": 1,
            "pareto": {"evidence": 0, "reachability": 0, "security_consequence": 0, "state_novelty": 0, "next_test_cost": 5}}
    strong = {"id": "b", "family": "B", "priority": 5,
              "pareto": {"evidence": 5, "reachability": 5, "security_consequence": 5, "state_novelty": 5, "next_test_cost": 1}}
    selected = pareto_frontier([weak, strong])
    assert {x["family"] for x in selected} == {"A", "B"}
