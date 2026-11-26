"""Model-facing V13 security tools backed by the canonical ledger."""
from __future__ import annotations

from collections import Counter
from typing import Any

from . import ledger
from .adaptive import allocate
from .operators import catalog
from .sequence import beam_variants


aggregate=ledger.aggregate


async def research_tool(runner: Any, args: dict) -> dict:
    op=args.get("op","operators")
    if op=="operators":return {"operators":catalog(),"note":"general metamorphic relations; not incident signatures"}
    if op=="protocol":return ledger.add_protocol(runner,dict(args.get("fragment") or {}))
    if op=="hypothesis":return ledger.add_hypothesis(runner,dict(args.get("hypothesis") or {}))
    if op=="materialize":return ledger.add_materialization(runner,dict(args.get("materialization") or {}))
    if op=="sequence_variants":
        row=ledger.require_visible(runner.store,runner.worker,str(args.get("hypothesis_id")),"hypothesis")
        config=runner.store.info()["config"].get("security",{})
        width=int(config.get("sequence_beam_width",16));depth=int(config.get("sequence_max_depth",12))
        return {"hypothesis":row["id"],"beam_width":width,"max_depth":depth,
            "variants":[[step.model_dump(mode="json") for step in seq]
                for seq in beam_variants(row.get("sequence",[]),beam_width=width,max_depth=depth)]}
    raise ValueError("op must be operators, protocol, hypothesis, materialize or sequence_variants")


async def experiment_tool(runner: Any, args: dict) -> dict:
    op=args.get("op","bind")
    if op=="bind":return ledger.bind_experiment(runner,dict(args.get("binding") or {}))
    if op=="list":return {"experiments":ledger.experiments(runner.store,worker=runner.worker)}
    if op=="inspect":
        row=ledger.require_visible(runner.store,runner.worker,str(args.get("id")))
        if row.get("kind") in ("review","finding_bundle"):raise PermissionError("host-only review records are not model-readable")
        return row
    if op=="bundle":
        from .replay import create_bundle
        return create_bundle(runner,str(args.get("id")))
    if op=="replay":
        from .replay import run_bundle
        return await run_bundle(runner,str(args.get("id")))
    raise ValueError("op must be bind, list, inspect, bundle or replay")


async def campaign_tool(runner: Any, args: dict) -> dict:
    op=args.get("op","status")
    if op=="status":
        rows=ledger.hypotheses(runner.store,worker=runner.worker)
        return {"hypotheses":len(rows),"status":dict(Counter(x.status for x in rows)),
            "protocol_fragments":len(ledger.protocols(runner.store,worker=runner.worker)),
            "phase_usage":runner.store.meta("security/phase_usage",{}),
            "authority":ledger.AUTHORITY}
    if op=="frontier":
        rows=ledger.hypotheses(runner.store,worker=runner.worker)
        slots=int(args.get("slots") if args.get("slots") is not None else min(8,max(1,len(rows))))
        fraction=float(runner.store.info()["config"].get("security",{}).get("minority_reserve_fraction",.2))
        return allocate(rows,slots,fraction)
    if op=="events":
        allowed={runner.worker,*ledger.ancestors(runner.store,runner.worker)};limit=max(1,min(1000,int(args.get("limit") if args.get("limit") is not None else 100)))
        return {"events":[e for e in runner.store.events(limit=100000)
            if e["kind"].startswith("security.") and e["kind"]!="security.bundle.reviewed"
            and e["data"].get("worker") in allowed and e["data"].get("record_kind") not in ("review","finding_bundle")][-limit:]}
    raise ValueError("op must be status, frontier or events")


# Compatibility handler. It deliberately refuses the V12.1 experiment payload
# and never accepts caller-controlled state, provenance, replay or status fields.
async def tool(runner: Any,args:dict)->dict:
    op=args.get("op","status")
    if op in ("model","protocol","hypothesis","materialize","sequence_variants","operators"):
        mapped={"model":"protocol"}.get(op,op);return await research_tool(runner,{**args,"op":mapped})
    if op in ("status","frontier","events"):return await campaign_tool(runner,args)
    if op=="experiment":raise ValueError("V13 requires security_experiment(op=bind) with a verified managed campaign; observations cannot be supplied by the model")
    raise ValueError("unsupported legacy security_discovery operation")

