"""Append-only V13 security ledger and host-owned evidence reducer."""
from __future__ import annotations

from collections import Counter
from itertools import combinations,product
import json
import time
from typing import Any

from ..store import digest, dumps
from .models import (ExperimentRequest, HypothesisProposal, MaterializationProposal,
                     ProtocolFragmentProposal, SecurityHypothesis)
from .operators import BY_ID


AUTHORITY = "host-derived from immutable campaign/evidence records; expert review still required"


def available(store: Any) -> bool:
    return bool(getattr(store, "has_table", lambda _: False)("security_records"))


def _campaign_id(store: Any) -> str:
    try:return str(store.info()["id"])
    except (ValueError,KeyError,TypeError):return store.path.name


def _body(row: Any) -> dict:
    return json.loads(row["body"] if hasattr(row,"keys") else row[6])


def record_id(store: Any, kind: str, worker: str, body: dict) -> str:
    """Return the deterministic identity used by :func:`append`."""
    campaign=_campaign_id(store);canonical=json.loads(dumps(body))
    return "SR-"+digest(dumps([campaign,kind,worker,canonical]).encode())[:32]


def append(store: Any, kind: str, worker: str, body: dict, *, links=(), links_to_new=()) -> dict:
    if not available(store):raise RuntimeError("V13 security ledger is unavailable in this legacy read-only session")
    campaign=_campaign_id(store);canonical=json.loads(dumps(body))
    ident=record_id(store,kind,worker,canonical)
    raw=dumps({"id":ident,"campaign":campaign,"kind":kind,"worker":worker,"body":canonical}).encode()
    artifact=store.put(raw);created=time.time()
    with store.transaction():
        store.db.execute("INSERT OR IGNORE INTO security_records VALUES(?,?,?,?,?,?,?)",
            (ident,campaign,kind,worker,created,artifact,dumps(canonical)))
        for source,target,relation in links:
            store.db.execute("INSERT OR IGNORE INTO security_links VALUES(?,?,?,?)",
                (source,target,relation,created))
        for source,relation in links_to_new:
            store.db.execute("INSERT OR IGNORE INTO security_links VALUES(?,?,?,?)",
                (source,ident,relation,created))
        store.event("security.recorded",record=ident,record_kind=kind,worker=worker,artifact=artifact)
    return {"id":ident,"campaign":campaign,"kind":kind,"worker":worker,"artifact":artifact,**canonical}


def all_records(store: Any, *, kinds: set[str] | None=None) -> list[dict]:
    if not available(store):return []
    query="SELECT id,campaign,kind,worker,created,artifact,body FROM security_records"
    args=[]
    if kinds:
        query+=" WHERE kind IN ("+",".join("?" for _ in kinds)+")";args=sorted(kinds)
    query+=" ORDER BY created,id"
    return [{"id":r[0],"campaign":r[1],"kind":r[2],"worker":r[3],"created":r[4],"artifact":r[5],**json.loads(r[6])}
            for r in store.db.execute(query,args)]


def record(store: Any, ident: str) -> dict:
    if not available(store):raise KeyError(ident)
    row=store.db.execute("SELECT id,campaign,kind,worker,created,artifact,body FROM security_records WHERE id=?",(ident,)).fetchone()
    if not row:raise KeyError(ident)
    return {"id":row[0],"campaign":row[1],"kind":row[2],"worker":row[3],"created":row[4],"artifact":row[5],**json.loads(row[6])}


def _lineage(store: Any) -> dict[str,list[str]]:
    result={}
    for event in store.events(limit=100000):
        if event["kind"]=="worker.started":
            data=event["data"];result[data.get("worker","")]=list(data.get("parents",[]))
    return result


def ancestors(store: Any, worker: str) -> set[str]:
    graph=_lineage(store);seen=set();stack=list(graph.get(worker,[]))
    while stack:
        item=stack.pop()
        if item in seen:continue
        seen.add(item);stack.extend(graph.get(item,[]))
    return seen


def visible_records(store: Any, worker: str) -> list[dict]:
    """Return the worker projection; siblings remain invisible to blind lanes."""
    allowed={worker,*ancestors(store,worker)}
    return [row for row in all_records(store) if row["worker"] in allowed]


def require_visible(store: Any, worker: str, ident: str, kind: str | None=None) -> dict:
    row=record(store,ident)
    if row["worker"] not in {worker,*ancestors(store,worker)}:raise PermissionError("security record is outside this worker lineage")
    if kind and row["kind"]!=kind:raise ValueError(f"expected {kind} record")
    return row


def _evidence(runner: Any, values: list[str], *, require_source=False) -> list[str]:
    if not values:raise ValueError("source-grounded records require evidence")
    result=[];source=False
    for ident in dict.fromkeys(values):
        if ident not in runner.allowed:raise PermissionError("evidence outside this trajectory")
        item=runner.store.evidence(ident)
        source=source or item.kind in ("source","research_record","property_check","command")
        result.append(ident)
    if require_source and not source:raise ValueError("record requires current source or derived source evidence")
    return result


def add_protocol(runner: Any, value: dict) -> dict:
    proposal=ProtocolFragmentProposal.model_validate(value)
    body=proposal.model_dump(mode="json");body["evidence"]=_evidence(runner,body["evidence"],require_source=True)
    return append(runner.store,"protocol",runner.worker,body)


def add_hypothesis(runner: Any, value: dict) -> dict:
    proposal=HypothesisProposal.model_validate(value);operator=proposal.operator
    if operator not in BY_ID:raise ValueError("hypothesis operator must come from the security operator catalog")
    data=proposal.model_dump(mode="json")
    data["lane"]=data.get("lane") or BY_ID[operator].lane
    data["evidence"]=_evidence(runner,data["evidence"],require_source=True)
    parents=[]
    for parent in data["parents"]:
        require_visible(runner.store,runner.worker,parent,"hypothesis");parents.append(parent)
    data["parents"]=parents
    row=append(runner.store,"hypothesis",runner.worker,data,
        links_to_new=[(parent,"parent") for parent in parents])
    runner.store.event("security.hypothesis.created",worker=runner.worker,hypothesis=row["id"],lane=data["lane"],operator=operator,status="proposed")
    return row


def add_materialization(runner: Any, value: dict) -> dict:
    proposal=MaterializationProposal.model_validate(value)
    hypothesis=require_visible(runner.store,runner.worker,proposal.hypothesis,"hypothesis")
    cfg=runner.store.info()["config"].get("security",{})
    if len(proposal.intent_sequence)>int(cfg.get("sequence_max_depth",12)):raise ValueError("intent sequence exceeds security.sequence_max_depth")
    if len(proposal.calls)>int(cfg.get("max_execution_steps",256)):raise ValueError("concrete plan exceeds security.max_execution_steps")
    evidence=_evidence(runner,proposal.evidence)
    body=proposal.model_dump(mode="json")|{"evidence":evidence,"hypothesis_worker":hypothesis["worker"]}
    row=append(runner.store,"materialization",runner.worker,body,
        links_to_new=[(hypothesis["id"],"materialized_by")])
    return row


def _campaign_rows(store: Any):
    for key,value in store.db.execute("SELECT key,value FROM metadata WHERE key LIKE 'v6/campaigns/%'"):
        worker=key.removeprefix("v6/campaigns/")
        for row in json.loads(value):yield worker,row


def _campaign_for(runner: Any, ident: str) -> tuple[str,dict]:
    for worker,row in _campaign_rows(runner.store):
        if row.get("id")!=ident:continue
        command=row.get("command")
        if worker!=runner.worker and command not in runner.allowed:raise PermissionError("campaign is outside this worker lineage")
        if not command or command not in runner.allowed:raise PermissionError("campaign command evidence is outside this trajectory")
        from ..property_lab import validate_command
        evidence=runner.store.evidence(command);validate_command(runner.store,evidence)
        if evidence.worker!=worker or evidence.meta.get("state_before")!=row.get("state_before"):
            raise ValueError("campaign command provenance mismatch")
        if row.get("changed_production") or row.get("status") in ("running","error","interrupted","source_integrity_failed","timeout","incomplete_output"):
            raise ValueError("campaign is incomplete or changed production source")
        return worker,row
    raise ValueError("unknown campaign")


def _feedback(store: Any, campaign: str) -> dict | None:
    for _,value in store.db.execute("SELECT key,value FROM metadata WHERE key LIKE 'v12/security/feedback/%'"):
        for row in json.loads(value):
            if row.get("campaign")==campaign:return row
    return None


def _compatible(left: dict, right: dict, field: str) -> bool:
    """Missing compatibility metadata is tolerated; disagreement is not."""
    return not left.get(field) or not right.get(field) or left.get(field)==right.get(field)


def _harness_artifacts(campaign: dict) -> dict[str,str]:
    """Capture immutable portable harness files without trusting mutable paths."""
    from pathlib import Path
    result={};artifacts=campaign.get("artifacts") or {}
    for name in campaign.get("artifact_paths",[]):
        path=Path(str(name))
        if path.is_absolute() or '..' in path.parts or not path.parts:continue
        if not (path.parts[0] in {'test','tests','script','scripts'} or path.name.endswith('.t.sol')):continue
        entry=artifacts.get(name) or (campaign.get("artifact_before") or {}).get(name)
        if isinstance(entry,dict) and isinstance(entry.get("sha"),str):result[str(name)]=entry["sha"]
    return result


def bind_experiment(runner: Any, value: dict) -> dict:
    request=ExperimentRequest.model_validate(value)
    hypothesis=require_visible(runner.store,runner.worker,request.hypothesis,"hypothesis")
    campaign_worker,campaign=_campaign_for(runner,request.campaign)
    feedback=_feedback(runner.store,request.campaign)
    outcome=(feedback or {}).get("outcome")
    witness=(feedback or {}).get("witness")
    materialization=None;related=None
    if request.role=="witness":
        materialization=require_visible(runner.store,runner.worker,str(request.materialization),"materialization")
        if materialization.get("hypothesis")!=hypothesis["id"]:
            raise ValueError("witness materialization belongs to another hypothesis")
    if request.role in ("witness","impact"):
        if outcome!="comparison_violation_observed" or not isinstance(witness,dict) or not witness.get("counterexample_artifact"):
            raise ValueError("witness/impact requires a provenance-bound generated comparison violation")
    if request.role=="control":
        related=require_visible(runner.store,runner.worker,request.related,"experiment")
        if related.get("hypothesis")!=hypothesis["id"] or related.get("role")!="witness":raise ValueError("control must relate to a witness for the same hypothesis")
        if related.get("campaign")==request.campaign:raise ValueError("causal control must use a distinct campaign")
        if campaign.get("baseline")!=related.get("baseline"):raise ValueError("causal control baseline differs from its witness")
        revision=(campaign.get("binding") or {}).get("graph_revision")
        if not _compatible({'value':revision},{'value':related.get('graph_revision')},'value'):raise ValueError("causal control graph revision differs from its witness")
        if not _compatible(campaign,related,'property'):raise ValueError("causal control property differs from its witness")
        if related.get('tool') and campaign.get('tool')!=related.get('tool'):raise ValueError("causal control tool differs from its witness")
        if related.get('environment_digest') and digest(dumps(campaign.get('environment',{})).encode())!=related.get('environment_digest'):
            raise ValueError("causal control environment differs from its witness")
        if outcome!="bounded_negative":raise ValueError("causal control must be a completed bounded-negative observation")
    elif request.role=="replay":
        related=require_visible(runner.store,runner.worker,request.related,"experiment")
        if related.get("hypothesis")!=hypothesis["id"] or related.get("role")!="witness":raise ValueError("replay must relate to a witness for the same hypothesis")
        if campaign.get("baseline")!=related.get("baseline"):raise ValueError("replay baseline differs from its witness")
        revision=(campaign.get("binding") or {}).get("graph_revision")
        if not _compatible({'value':revision},{'value':related.get('graph_revision')},'value'):raise ValueError("replay graph revision differs from its witness")
        if campaign_worker==related.get("campaign_worker"):raise ValueError("independent replay requires a distinct worker")
        if campaign.get("replay_of")!=related.get("campaign"):raise ValueError("replay campaign is not bound to the witness campaign")
        if outcome!="comparison_violation_observed" or witness!=related.get("witness"):
            raise ValueError("replay did not reproduce the exact bound witness")
    elif request.role=="impact":
        related=require_visible(runner.store,runner.worker,request.related,"experiment")
        if related.get("hypothesis")!=hypothesis["id"] or related.get("role") not in ("witness","replay"):
            raise ValueError("impact must extend a witness or replay for the same hypothesis")
        if related.get("campaign")==request.campaign:raise ValueError("impact extension requires a distinct campaign")
        if campaign.get("baseline")!=related.get("baseline"):
            raise ValueError("impact extension baseline differs from its support experiment")
    if related is not None:
        materialization=require_visible(runner.store,runner.worker,related.get("materialization"),"materialization")
        if materialization.get("hypothesis")!=hypothesis["id"]:raise ValueError("support materialization belongs to another hypothesis")
        revision=(campaign.get("binding") or {}).get("graph_revision")
        if not _compatible({'value':revision},{'value':related.get('graph_revision')},'value'):raise ValueError("support graph revision differs from its related experiment")
        if not _compatible(campaign,related,'property'):raise ValueError("support property differs from its related experiment")
        if related.get('configuration_digest') and digest(dumps(campaign.get('effective_configuration',{})).encode())!=related.get('configuration_digest'):
            raise ValueError("support effective configuration differs from its related experiment")
    revision=(campaign.get("binding") or {}).get("graph_revision")
    body={"hypothesis":hypothesis["id"],"campaign":request.campaign,"campaign_worker":campaign_worker,
          "command":campaign["command"],"role":request.role,"related":request.related,
          "materialization":materialization["id"],"baseline":campaign.get("baseline"),"graph_revision":revision,
          "property":campaign.get("property"),"tool":campaign.get("tool"),
          "environment_digest":digest(dumps(campaign.get("environment",{})).encode()),
          "configuration_digest":digest(dumps(campaign.get("effective_configuration",{})).encode()),
          "harness_artifacts":_harness_artifacts(campaign),"production_integrity":True,
          "state_before":campaign.get("state_before"),"outcome":outcome,"witness":witness,
          "impact":request.impact,"status":campaign.get("status"),"authority":"verified managed campaign binding"}
    links=[(hypothesis["id"],request.role),(materialization["id"],"executed_by")]
    if related is not None:links.append((related["id"],"related_"+request.role))
    row=append(runner.store,"experiment",runner.worker,body,links_to_new=links)
    runner.store.event("security.experiment.bound",worker=runner.worker,hypothesis=hypothesis["id"],experiment=row["id"],role=request.role,campaign=request.campaign)
    return row


def add_yield(runner: Any, value: float, family: str) -> dict:
    value=float(value)
    if not 0<=value<=1:raise ValueError("yield must be 0..1")
    if not isinstance(family,str) or not family or len(family)>256:raise ValueError("family must be a bounded string")
    return append(runner.store,"yield",runner.worker,{"family":family,"value":value})


def _rows(store: Any, worker: str | None) -> list[dict]:
    return visible_records(store,worker) if worker is not None else all_records(store)


def support_bundles(store: Any, hypothesis: dict, *, worker: str | None=None) -> list[dict]:
    """Build immutable complete support closures for one hypothesis.

    A bundle chooses exact records.  Later experiments therefore create another
    bundle instead of invalidating a previously reviewed finding.
    """
    rows=_rows(store,worker);hid=hypothesis["id"]
    materializations={x["id"]:x for x in rows if x["kind"]=="materialization" and x.get("hypothesis")==hid}
    experiments=[x for x in rows if x["kind"]=="experiment" and x.get("hypothesis")==hid]
    witnesses=sorted((x for x in experiments if x.get("role")=="witness" and x.get("materialization") in materializations),key=lambda x:x["id"])
    required=max(1,int(store.info()["config"].get("security",{}).get("independent_replays",1)))
    result=[]
    for witness in witnesses:
        controls=sorted((x for x in experiments if x.get("role")=="control" and x.get("related")==witness["id"]),key=lambda x:x["id"])
        impacts=sorted((x for x in experiments if x.get("role")=="impact" and x.get("related") in {witness["id"],*[r["id"] for r in experiments if r.get("role")=="replay" and r.get("related")==witness["id"]]}),key=lambda x:x["id"])
        replay_by_worker={}
        for replay in sorted((x for x in experiments if x.get("role")=="replay" and x.get("related")==witness["id"]),key=lambda x:x["id"]):
            owner=replay.get("campaign_worker")
            if owner and owner!=witness.get("campaign_worker"):replay_by_worker.setdefault(owner,replay)
        replays=list(replay_by_worker.values())
        if len(replays)<required or not controls or not impacts:continue
        replay_sets=list(combinations(sorted(replays,key=lambda x:(x.get("campaign_worker",""),x["id"])),required))[:64]
        for control,impact,selected_replays in product(controls,impacts,replay_sets):
            support=[materializations[witness["materialization"]],witness,control,*selected_replays,impact]
            record_ids=sorted(x["id"] for x in support)
            command_ids=sorted({x.get("command") for x in support if x.get("command")})
            source_ids=sorted(set(hypothesis.get("evidence",[]))|{eid for x in support for eid in x.get("evidence",[])})
            evidence_ids=sorted(set(command_ids)|set(source_ids))
            harnesses={}
            for item in support:
                for path,sha in (item.get("harness_artifacts") or {}).items():
                    harnesses[f'{item["id"]}/{path}']={"path":path,"sha":sha,"record":item["id"]}
            baseline=witness.get("baseline");revision=witness.get("graph_revision")
            body={"hypothesis_id":hid,"materialization":witness["materialization"],"witness":witness["id"],
                "control":control["id"],"replays":[x["id"] for x in selected_replays],"impact":impact["id"],
                "record_ids":record_ids,"command_ids":command_ids,"source_evidence_ids":source_ids,
                "baseline":baseline,"graph_revision":revision}
            bundle_digest=digest(dumps(body).encode())
            owners=sorted({x["worker"] for x in support});campaign_workers=sorted({x.get("campaign_worker") for x in support if x.get("campaign_worker")})
            result.append(body|{"bundle_digest":bundle_digest,"evidence_ids":evidence_ids,"record_workers":owners,
                "support_workers":campaign_workers,"harness_artifacts":harnesses})
    unique={x["bundle_digest"]:x for x in result}
    return [unique[k] for k in sorted(unique)]


def _bundle_review_state(store: Any, hypothesis_id: str, bundle_digest: str, *, worker: str | None=None) -> tuple[str,dict|None]:
    reviews=[x for x in _rows(store,worker) if x["kind"]=="review" and x.get("hypothesis_id")==hypothesis_id and x.get("bundle_digest")==bundle_digest and x.get("assessment_status")=="valid"]
    supported=[x for x in reviews if x.get("verdict")=="supported" and x.get("cited_evidence")]
    contradicted=[x for x in reviews if x.get("verdict")=="contradicted" and x.get("cited_evidence")]
    if supported and contradicted:return "disputed",sorted(supported+contradicted,key=lambda x:x["id"])[-1]
    if contradicted:return "refuted",sorted(contradicted,key=lambda x:x["id"])[-1]
    if supported:return "supported",sorted(supported,key=lambda x:x["id"])[-1]
    return ("inconclusive" if reviews else "missing"),None


def bundle_review_state(store: Any, hypothesis_id: str, bundle_digest: str, *, worker: str | None=None) -> str:
    return _bundle_review_state(store,hypothesis_id,bundle_digest,worker=worker)[0]


def record_review(store: Any, *, hypothesis_id: str, bundle_digest: str, reviewer_candidate: str,
        reviewer_actor: str, exposed_evidence: list[str], cited_evidence: list[str], verdict: str,
        reason: str, artifact: str, provider: str | None=None) -> dict:
    """Write a host-validated assessment for one exact visible support bundle."""
    if verdict not in ("supported","contradicted","insufficient"):raise ValueError("invalid bundle review verdict")
    candidate=store.candidate(reviewer_candidate)
    if candidate.status=='failed':raise ValueError("failed candidate cannot own a bundle review")
    hypothesis=require_visible(store,reviewer_candidate,hypothesis_id,"hypothesis")
    bundle=next((x for x in support_bundles(store,hypothesis,worker=reviewer_candidate) if x["bundle_digest"]==bundle_digest),None)
    if bundle is None:raise PermissionError("support bundle is outside the reviewer lineage")
    exposed=set(exposed_evidence);cited=set(cited_evidence);required=set(bundle["evidence_ids"])
    if not required<=set(candidate.evidence):raise PermissionError("review candidate does not own the complete support evidence")
    for eid in required:store.evidence(eid)
    store.get(artifact)
    if not required<=exposed:raise ValueError("review did not expose the complete support bundle evidence")
    if not cited<=required:raise ValueError("review cites evidence outside its support bundle")
    if verdict in ("supported","contradicted") and not cited:raise ValueError("decisive review requires bundle evidence")
    body={"hypothesis_id":hypothesis_id,"bundle_digest":bundle_digest,"record_ids":bundle["record_ids"],
        "reviewer_candidate":reviewer_candidate,"reviewer_actor":reviewer_actor,
        "exposed_evidence":sorted(exposed),"cited_evidence":sorted(cited),"verdict":verdict,
        "reason":str(reason)[:4000],"artifact":artifact,"provider":provider,
        "assessment_status":"valid","authority":"host-validated bundle-scoped adversarial assessment"}
    review=append(store,"review",reviewer_candidate,body,links_to_new=[(hypothesis_id,"reviewed_by")])
    # The portable finding bundle is created only for a positive assessment.
    if verdict=="supported":
        finding={"hypothesis_id":hypothesis_id,"bundle_digest":bundle_digest,"review":review["id"],
            "record_ids":bundle["record_ids"],"evidence_ids":bundle["evidence_ids"],
            "command_ids":bundle["command_ids"],"source_evidence_ids":bundle["source_evidence_ids"],
            "baseline":bundle["baseline"],"graph_revision":bundle["graph_revision"],
            "harness_artifacts":bundle["harness_artifacts"],"reviewer_candidate":reviewer_candidate,
            "support_workers":bundle["support_workers"],"record_workers":bundle["record_workers"],
            "materialization":bundle["materialization"],"witness":bundle["witness"],"control":bundle["control"],
            "replays":bundle["replays"],"impact":bundle["impact"],
            "authority":"content-addressed reviewed support bundle"}
        append(store,"finding_bundle",reviewer_candidate,finding,
            links_to_new=[(hypothesis_id,"finding_bundle"),(review["id"],"supports_finding")])
    store.event("security.bundle.reviewed",worker=reviewer_candidate,hypothesis=hypothesis_id,bundle=bundle_digest,verdict=verdict)
    return review


def finding_bundle(store: Any, hypothesis_id: str, bundle_digest: str, *, worker: str | None=None) -> dict | None:
    rows=[x for x in _rows(store,worker) if x["kind"]=="finding_bundle" and x.get("hypothesis_id")==hypothesis_id and x.get("bundle_digest")==bundle_digest]
    return sorted(rows,key=lambda x:x["id"])[-1] if rows else None


def derive(store: Any, hypothesis: dict, *, worker: str | None=None) -> SecurityHypothesis:
    rows=_rows(store,worker);hid=hypothesis["id"]
    materialized=[x for x in rows if x["kind"]=="materialization" and x.get("hypothesis")==hid]
    experiments=[x for x in rows if x["kind"]=="experiment" and x.get("hypothesis")==hid]
    witnesses=[x for x in experiments if x.get("role")=="witness"]
    controls=[x for x in experiments if x.get("role")=="control" and x.get("related") in {w["id"] for w in witnesses}]
    replays=[x for x in experiments if x.get("role")=="replay" and x.get("related") in {w["id"] for w in witnesses}]
    impacts=[x for x in experiments if x.get("role")=="impact"]
    distinct_replays={x.get("campaign_worker") for x in replays if x.get("campaign_worker")}
    required=int(store.info()["config"].get("security",{}).get("independent_replays",1))
    status="proposed"
    if materialized:status="executable"
    if witnesses:status="observed"
    if witnesses and controls:status="controlled"
    if witnesses and controls and len(distinct_replays)>=required:status="replayed"
    bundles=support_bundles(store,hypothesis,worker=worker)
    reviewed=[]
    for bundle in bundles:
        state,review=_bundle_review_state(store,hid,bundle["bundle_digest"],worker=worker)
        reviewed.append(bundle|{"review_state":state,"review_worker":review.get("reviewer_candidate") if review else None})
    # A positive immutable finding bundle remains selectable even if a very
    # large later experiment frontier is bounded during combination search.
    known={x['bundle_digest'] for x in reviewed}
    for persisted in (x for x in rows if x['kind']=='finding_bundle' and x.get('hypothesis_id')==hid and x.get('bundle_digest') not in known):
        state,review=_bundle_review_state(store,hid,persisted['bundle_digest'],worker=worker)
        reviewed.append({k:persisted.get(k) for k in ('bundle_digest','record_ids','evidence_ids','command_ids','source_evidence_ids','baseline','graph_revision','harness_artifacts','support_workers','record_workers','materialization','witness','control','replays','impact')}
            |{'review_state':state,'review_worker':review.get('reviewer_candidate') if review else persisted.get('reviewer_candidate')})
    priority={"supported":0,"disputed":1,"inconclusive":2,"missing":3,"refuted":4}
    selected=min(reviewed,key=lambda x:(priority.get(x["review_state"],9),x["bundle_digest"])) if reviewed else None
    if any(x["review_state"]=="supported" for x in reviewed):status="reportable"
    elif reviewed and all(x["review_state"]=="refuted" for x in reviewed):status="refuted"
    elif reviewed:status="inconclusive"
    review_state=selected["review_state"] if selected else "missing"
    data={k:v for k,v in hypothesis.items() if k not in ("campaign","kind","created","artifact")}
    data.update(status=status,observations=experiments,gates={
        "materialization":bool(materialized),"witness":bool(witnesses),"causal_control":bool(controls),
        "independent_replays":{"observed":len(distinct_replays),"required":required},
        "impact":bool(impacts),"fresh_review":review_state=="supported","review_state":review_state,
        "selected_bundle":selected},authority=AUTHORITY)
    return SecurityHypothesis.model_validate(data)


def hypotheses(store: Any, *, worker: str | None=None) -> list[SecurityHypothesis]:
    rows=visible_records(store,worker) if worker else all_records(store)
    return [derive(store,row,worker=worker) for row in rows if row["kind"]=="hypothesis"]


def protocols(store: Any, *, worker: str | None=None) -> list[dict]:
    rows=visible_records(store,worker) if worker else all_records(store)
    return [row for row in rows if row["kind"]=="protocol"]


def experiments(store: Any, *, worker: str | None=None) -> list[dict]:
    rows=visible_records(store,worker) if worker else all_records(store)
    return [row for row in rows if row["kind"] in ("materialization","experiment","replay_bundle")]


def legacy_summary(store: Any) -> dict:
    counts=Counter();workers=set()
    for key,value in store.db.execute("SELECT key,value FROM metadata WHERE key LIKE 'security/discovery/state/%'"):
        workers.add(key.rsplit('/',1)[-1])
        try:
            raw=json.loads(value);counts["protocol"]+=len(raw.get("protocol",[]));counts["hypotheses"]+=len(raw.get("hypotheses",[]))
        except (ValueError,TypeError):counts["invalid"]+=1
    return {"workers":len(workers),**dict(counts),"read_only":not available(store),
        "authority":"legacy_untrusted; excluded from V13 promotion"}


def aggregate(store: Any) -> dict:
    rows=hypotheses(store);status=Counter(x.status for x in rows);lanes=Counter(x.lane for x in rows)
    phase_usage=store.meta("security/phase_usage",{})
    return {"schema_version":getattr(store,"schema_version",lambda:0)(),"protocol_fragments":len(protocols(store)),
        "hypotheses":len(rows),"status":dict(status),"lanes":dict(lanes),"phase_usage":phase_usage,
        "findings":[x.model_dump(mode="json") for x in rows if x.status in ("controlled","replayed","reportable")],
        "reportable":[x.model_dump(mode="json") for x in rows if x.status=="reportable"],
        "legacy":legacy_summary(store),"authority":AUTHORITY}

