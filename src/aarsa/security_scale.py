"""Execution-fed security scaling and concrete Foundry harness synthesis."""
from __future__ import annotations

import json
import re
from pathlib import Path

from .research import page
from .store import digest, dumps
from .security_observations import classify, generated_witness, same_witness, observation_identity


ADDRESS = re.compile(r"0x[0-9a-fA-F]{40}\Z")
HEX = re.compile(r"0x(?:[0-9a-fA-F]{2})*\Z")


def _graph(runner, args):
    from .security_graph import resolve_graph
    return resolve_graph(runner, args)


def _all_candidates(graph):
    rows = list(graph.get("exploit_candidates", []))
    rows += list(graph.get("reserved_candidates", []))
    rows += list(graph.get("exploit_synthesis", {}).get("generated_children", []))
    return {x["id"]: x for x in rows}


def feedback_key(worker):
    return "v12/security/feedback/" + worker


def _feedback(runner, graph):
    # Never let a blind sibling's metadata or output leak into this worker.
    rows = runner.store.meta(feedback_key(runner.worker), [])
    return [row for row in rows if row.get("graph_revision") == graph["revision"]]


def _campaign(runner, ident):
    for row in runner.store.meta("v6/campaigns/" + runner.worker, []):
        if row.get("id") == ident:
            return row
    raise ValueError("campaign is not in this trajectory")


def _execution_frontier(graph, feedback):
    candidates = _all_candidates(graph)
    grouped = {}
    for row in feedback:
        if row.get("candidate") not in candidates:
            continue
        if graph.get("revision") and row.get("graph_revision") != graph["revision"]:
            continue
        grouped.setdefault(row["candidate"], []).append(row)
    population = []
    for ident, candidate in candidates.items():
        item = json.loads(json.dumps(candidate))
        observations = grouped.get(ident, [])
        unique = {observation_identity(row):row for row in observations}
        counts = {}
        for row in unique.values():
            outcome = row.get("outcome", "legacy_unclassified")
            counts[outcome] = counts.get(outcome, 0) + 1
        # Static ranks are not changed by unaudited campaign results. The
        # separate review state is explicit, never a correctness probability.
        item["execution_feedback"] = {"observations":len(observations), "distinct_outcomes":counts,
            "positive":counts.get("comparison_violation_observed",0),
            "bounded_negative":counts.get("bounded_negative",0),
            "invalid_or_incomplete":counts.get("invalid_or_incomplete",0),
            "replays":sum(bool(x.get("replay_of")) for x in observations),
            "independent_replays":0, "state_regions":0,
            "causal_support":"unadjudicated"}
        item["review_status"] = ("review_required" if observations else "untested")
        item["authority"] = ("execution observation; independent specification review required"
                             if observations else candidate.get("authority"))
        population.append(item)
    # Preserve the whole hypothesis inventory. Test-time scaling must not turn
    # a cheap static score into a pre-execution correctness gate.
    return sorted(population, key=lambda x: (
        0 if x["id"] in grouped else 1,
        -x["execution_feedback"]["positive"],
        -x.get("priority", 0), x["id"]))


def _address(value):
    # Hex byte strings bypass Solidity's checksum rule for bare address literals.
    return 'address(bytes20(hex"' + value[2:].lower() + '"))'


def _validate_step(step):
    if not isinstance(step, dict) or set(step) - {"target", "actor", "calldata", "value", "repeat"}:
        raise ValueError("each sequence step accepts target, actor, calldata, value and repeat")
    target = step.get("target")
    actor = step.get("actor")
    calldata = step.get("calldata")
    if not isinstance(target, str) or not ADDRESS.fullmatch(target):
        raise ValueError("step target must be a hex address")
    if not isinstance(actor, str) or not ADDRESS.fullmatch(actor):
        raise ValueError("step actor must be a hex address")
    if not isinstance(calldata, str) or not HEX.fullmatch(calldata):
        raise ValueError("step calldata must be even-length hex bytes")
    value = step.get("value", 0)
    repeat = step.get("repeat", 1)
    if type(value) is not int or value < 0 or value > 2**256 - 1:
        raise ValueError("step value must be uint256")
    if type(repeat) is not int or not 1 <= repeat <= 256:
        raise ValueError("step repeat must be 1..256")
    return {"target": target.lower(), "actor": actor.lower(), "calldata": calldata[2:].lower(), "value": value, "repeat": repeat}


def _calls(name, steps):
    lines = [f"    function {name}() internal {{"]
    for step in steps:
        lines.append(f"        vm.startPrank({_address(step['actor'])});")
        lines.append(f"        for (uint256 i = 0; i < {step['repeat']}; i++) {{")
        lines.append(f"            (bool ok,) = {_address(step['target'])}.call{{value: {step['value']}}}(hex\"{step['calldata']}\");")
        lines.append('            require(ok, "candidate call reverted");')
        lines.append("        }")
        lines.append("        vm.stopPrank();")
    lines.append("    }")
    return "\n".join(lines)


def _harness(candidate, args):
    positive = args.get("positive")
    negative = args.get("negative")
    if not isinstance(positive, list) or not positive or len(positive) > 64:
        raise ValueError("positive must contain 1..64 concrete call steps")
    if not isinstance(negative, list) or not negative or len(negative) > 64:
        raise ValueError("negative must contain 1..64 causal-control steps")
    positive = [_validate_step(x) for x in positive]
    negative = [_validate_step(x) for x in negative]
    actor = args.get("measure_actor", positive[0]["actor"])
    if not isinstance(actor, str) or not ADDRESS.fullmatch(actor):
        raise ValueError("measure_actor must be a hex address")
    actor = actor.lower()
    token = args.get("token")
    if token is not None and (not isinstance(token, str) or not ADDRESS.fullmatch(token)):
        raise ValueError("token must be a hex address")
    token = token.lower() if token is not None else None
    measure_target = args.get("measure_target", positive[-1]["target"])
    measure_calldata = args.get("measure_calldata", "0x")
    if not isinstance(measure_target, str) or not ADDRESS.fullmatch(measure_target):
        raise ValueError("measure_target must be a hex address")
    measure_target = measure_target.lower()
    if not isinstance(measure_calldata, str) or not HEX.fullmatch(measure_calldata):
        raise ValueError("measure_calldata must be even-length hex bytes")
    measure_calldata = measure_calldata.lower()
    contract_name = "Aarsa_" + digest(dumps([candidate["id"], positive, negative, actor, token,
                                              measure_target, measure_calldata]).encode())[:16]
    balance = (f"IERC20({_address(token)}).balanceOf({_address(actor)})" if token else f"{_address(actor)}.balance")
    source = f'''// SPDX-License-Identifier: UNLICENSED
pragma solidity ^0.8.19;

import {{Test}} from "forge-std/Test.sol";

interface IERC20 {{ function balanceOf(address) external view returns (uint256); }}

/// Generated from {candidate['id']}.
/// Local simulation/fork only. A failing assertion is an observation, not a verdict.
contract {contract_name} is Test {{
    function setUp() public {{
        vm.deal({_address(actor)}, 1_000_000 ether);
    }}

    function _value() internal view returns (uint256) {{ return {balance}; }}

    function _derived() internal view returns (bytes32) {{
        (bool ok, bytes memory data) = {_address(measure_target)}.staticcall(hex"{measure_calldata[2:]}");
        return keccak256(abi.encode(ok, data));
    }}

{_calls('_positive', positive)}

{_calls('_negative', negative)}

    function test_AarsaCandidateWithCausalControl() public {{
        uint256 snapshot = vm.snapshot();
        uint256 valueBefore = _value();
        bytes32 derivedBefore = _derived();
        _positive();
        int256 positiveGain = int256(_value()) - int256(valueBefore);
        bytes32 positiveDerived = _derived();
        require(vm.revertTo(snapshot), "snapshot restore failed");

        snapshot = vm.snapshot();
        valueBefore = _value();
        _negative();
        int256 negativeGain = int256(_value()) - int256(valueBefore);
        bytes32 negativeDerived = _derived();
        require(vm.revertTo(snapshot), "control restore failed");

        assertEq(derivedBefore, _derived(), "test isolation failed");
        assertLe(positiveGain, negativeGain, "candidate creates excess realizable value");
        assertEq(positiveDerived, negativeDerived, "candidate diverges from causal control state");
    }}
}}
'''
    return contract_name, source


def _write_harness(runner, candidate, args):
    name, source = _harness(candidate, args)
    rel = Path("test") / "aarsa-generated" / (name + ".t.sol")
    if runner.read_only or runner.cfg.execution == "disabled" or not runner.cfg.allow_edits:
        raise PermissionError("harness generation requires local execution and edit permission")
    runner.runtime.guard()
    if len(source.encode()) > runner.cfg.max_file_bytes:
        raise ValueError("generated harness exceeds workspace file bound")
    path = runner.path(rel.as_posix())
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_text() != source:
        raise ValueError("deterministic harness path contains different source")
    from .workspace import atomic_write
    atomic_write(path, source.encode(), 0o600)
    artifact = runner.store.put(source.encode())
    runner.store.event("security.harness_generated", worker=runner.worker, candidate=candidate["id"],
                       path=rel.as_posix(), artifact=artifact)
    return name, rel, artifact


def _record_feedback(runner, graph, candidate_id, campaign, *, contract=None, property_id=None):
    expected_binding = {"candidate": candidate_id, "graph_revision": graph["revision"],
                        "baseline": graph["baseline"]}
    binding = campaign.get("binding")
    provenance_bound = binding == expected_binding
    if (contract or property_id) and not provenance_bound:
        raise ValueError("generated security experiment is not bound to its candidate, graph revision and baseline")
    command = campaign.get("command")
    if command:
        if command not in runner.allowed:
            raise PermissionError("campaign command evidence is outside this trajectory")
        from .property_lab import validate_command
        evidence = runner.store.evidence(command)
        validate_command(runner.store, evidence)
        if (evidence.worker != runner.worker or evidence.meta.get("baseline_sha") != graph["baseline"]
            or evidence.meta.get("state_before") != campaign.get("state_before")):
            raise ValueError("campaign provenance does not match trajectory, graph baseline or recorded workspace")
        # Reconcile the adapter's interpretation with captured command bytes.
        # A metadata row or a command from a different adapter is insufficient.
        from .experiments import ADAPTERS, interpret
        from .campaign_lifecycle import result_details, classify_details
        raw = json.loads(runner.store.get(evidence.artifact))
        adapter = ADAPTERS.get(campaign.get("tool"))
        if not adapter or raw.get("argv",[])[:len(adapter)] != list(adapter):
            raise ValueError("campaign adapter does not match recorded command")
        if campaign.get("status") not in ("source_integrity_failed", "error", "interrupted"):
            details = result_details(campaign["tool"], raw, campaign.get("artifacts",{}), runner.store, runner.root)
            status = interpret(campaign["tool"],raw)
            if status not in ("timeout","incomplete_output"):
                status = classify_details(campaign["tool"],status,details,raw)
            if status != campaign.get("status") or details != campaign.get("details"):
                raise ValueError("campaign classification does not match captured command")
    elif campaign.get("status") not in ("error", "interrupted"):
        raise ValueError("campaign has no captured command")
    witness = generated_witness(campaign, contract, property_id) if contract and property_id else None
    if witness and witness.get("counterexample_artifact"):
        native = json.loads(runner.store.get(witness["counterexample_artifact"]))
        if not isinstance(native,(dict,list)) or not native:
            witness["counterexample_artifact"] = None
    row = {"candidate": candidate_id, "campaign": campaign["id"], "command": command,
           "status": campaign.get("status"), "property":property_id or campaign.get("property"),
           "graph_revision":graph["revision"], "baseline":graph["baseline"],
           "replay_of": campaign.get("replay_of"), "worker": runner.worker,
           "provenance_binding": "verified" if provenance_bound else "unbound_manual",
           **classify(campaign, witness)}
    key = feedback_key(runner.worker)
    feedback = runner.store.meta(key, [])
    existing = next((x for x in feedback if x.get("candidate") == candidate_id and x.get("campaign") == campaign["id"] and x.get("graph_revision") == graph["revision"]), None)
    if existing:
        return existing
    # Full immutable observation remains available in the event archive even
    # if the bounded live review index rolls over.
    artifact = runner.store.put(dumps(row).encode())
    feedback.append(dict(row, observation_artifact=artifact))
    runner.store.set_meta(key, feedback[-4096:])
    runner.store.event("security.scale_observed", worker=runner.worker, candidate=candidate_id,
                       campaign=campaign["id"], status=row["status"], outcome=row["outcome"], graph_revision=graph["revision"], observation_artifact=artifact)
    return dict(row, observation_artifact=artifact)


def _pinned_args(args):
    args = dict(args)
    positive = args.get("positive")
    if isinstance(positive,list) and positive and isinstance(positive[0],dict) and isinstance(positive[-1],dict):
        args.setdefault("measure_actor", positive[0].get("actor"))
        args.setdefault("measure_target", positive[-1].get("target"))
    args.setdefault("measure_calldata", "0x")
    return args


def _property_id(candidate, graph, args):
    return digest(dumps(["v12-generated-comparison", graph["revision"], candidate["id"],
        [_validate_step(x) for x in args["negative"]], args.get("measure_actor"),
        args.get("token"), args.get("measure_target"), args.get("measure_calldata")]).encode())


async def _run_harness(runner, graph, candidate, args):
    from .experiments import campaign
    name, rel, artifact = _write_harness(runner, candidate, args)
    property_id = _property_id(candidate, graph, args)
    result = await campaign(runner, {"op": "run", "tool": "foundry",
                            "arguments": ["--match-contract", "^" + name + "$"], "cwd": ".",
                            "artifacts": [rel.as_posix()], "timeout": args.get("timeout"),
                            "binding": {"candidate": candidate["id"], "graph_revision": graph["revision"],
                                        "baseline": graph["baseline"]}})
    before = result.get("artifact_before", {}).get(rel.as_posix(), {}).get("sha")
    after = result.get("artifacts", {}).get(rel.as_posix(), {}).get("sha")
    if result.get("command") and (before != artifact or after != artifact):
        result = dict(result, status="source_integrity_failed", changed_production=[rel.as_posix()])
    feedback = _record_feedback(runner, graph, candidate["id"], result, contract=name, property_id=property_id)
    return {"contract": name, "path": rel.as_posix(), "artifact": artifact,
            "campaign": result, "feedback": feedback}


async def tool(runner, args):
    op = args.get("op", "plan")
    graph = _graph(runner, args)
    candidates = _all_candidates(graph)
    context = {"graph_revision":graph["revision"], "baseline":graph["baseline"]}
    if op == "plan":
        active = graph.get("exploit_candidates", [])
        return page(active, args) | context | {"lanes":graph.get("scaling_lanes", []),
            "reserve_count":len(graph.get("reserved_candidates", [])),
            "method":graph.get("exploit_synthesis", {}).get("method")}
    if op == "reserve":
        return page(graph.get("reserved_candidates", []), args) | context
    if op == "boundaries":
        rows = graph.get("boundary_recipes", []) + graph.get("semantic_obligations", [])
        query = args.get("query", "")
        if query:
            rows = [x for x in rows if query.casefold() in dumps(x).casefold()]
        return page(rows, args) | context
    if op == "frontier":
        rows = _feedback(runner, graph)
        return page(_execution_frontier(graph, rows), args) | context | {"feedback_records":len(rows),
            "selection":"complete execution review inventory; no static pre-execution pruning or unadjudicated evidence promotion"}
    if op not in ("observe", "harness", "execute"):
        raise ValueError("op must be plan, reserve, boundaries, observe, frontier, harness or execute")
    candidate_id = args.get("candidate")
    if candidate_id not in candidates:
        raise ValueError("unknown candidate in this graph revision")
    if op == "observe":
        campaign = _campaign(runner, args.get("campaign"))
        return _record_feedback(runner, graph, candidate_id, campaign)
    args = _pinned_args(args)
    if op == "harness":
        name, rel, artifact = _write_harness(runner, candidates[candidate_id], args)
        return context | {"candidate":candidate_id, "path":rel.as_posix(), "artifact":artifact,
                "contract":name, "command":["forge", "test", "--match-contract", "^"+name+"$", "-vvv"],
                "authority":"generated local harness; comparisons require specification review"}
    cap = args.get("minimize_runs", 12)
    if type(cap) is not int or not 0 <= cap <= 32:
        raise ValueError("minimize_runs must be 0..32")
    baseline = await _run_harness(runner, graph, candidates[candidate_id], args)
    original = (baseline.get("feedback") or {}).get("witness")
    minimized = list(args["positive"])
    history = [baseline]
    accepted = baseline
    status = "disabled" if not cap else "no_exact_witness"
    if cap and original and original.get("counterexample_artifact"):
        status = "bounded_exact_witness_check"
        index = 0
        while len(minimized)>1 and index<len(minimized) and len(history)-1<cap:
            trial = minimized[:index]+minimized[index+1:]
            result = await _run_harness(runner,graph,candidates[candidate_id],args|{"positive":trial})
            history.append(result)
            if same_witness(original,(result.get("feedback") or {}).get("witness")):
                minimized, accepted = trial, result
            else:
                index += 1
        # No monotonicity assumption for repetition counts. Try only an
        # immediate reduction and accept only the identical native witness.
        for index in range(len(minimized)):
            while len(history)-1<cap and int(minimized[index].get("repeat",1))>1:
                trial = [dict(x) for x in minimized]
                trial[index]["repeat"] = int(trial[index]["repeat"])-1
                result = await _run_harness(runner,graph,candidates[candidate_id],args|{"positive":trial})
                history.append(result)
                if not same_witness(original,(result.get("feedback") or {}).get("witness")):
                    break
                minimized, accepted = trial, result
    return context | {"candidate":candidate_id,"baseline":baseline,"accepted":accepted,
        "minimized_positive":minimized,"minimization_status":status,"attempts":len(history),
        "campaigns":history,"frontier":_execution_frontier(graph,_feedback(runner,graph)),
        "authority":"local observations only; exact-witness reduction is bounded, not a minimality or exploitability proof"}
