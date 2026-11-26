"""Smart-contract vulnerability-discovery cartridge registration."""
from __future__ import annotations

from ..domain import Cartridge, CommandSpec, DomainTool
from .adaptive import PROFILES
from .campaign import campaign_tool, experiment_tool, research_tool
from .views import inspect


def _object(properties):return {"type":"object","properties":properties,"required":list(properties),"additionalProperties":False}
def _nullable(schema):return {"anyOf":[schema,{"type":"null"}]}
_S={"type":"string"};_SS={"type":"array","items":_S}
_INTENT=_object({"action":_S,"actor":_S,"precondition":_S,"expected_transition":_S})
_CALL=_object({"target":_S,"actor":_S,"calldata":_S,"value":{"type":"integer"},"repeat":{"type":"integer"}})
_FRAGMENT=_object({"kind":{"type":"string","enum":["asset","liability","trust_boundary","state_transition","role","external_dependency","proxy","callback","invariant","value_flow"]},
    "subject":_S,"statement":_S,"evidence":_SS,"uncertainty":{"type":"number"},"contradictions":_SS})
_HYPOTHESIS=_object({"lane":_nullable({"type":"string","enum":["accounting","numeric","identity","lifecycle","temporal","authorization","composition","governance"]}),
    "operator":_S,"property":_S,"targets":_SS,"attacker_capabilities":_SS,"preconditions":_SS,
    "sequence":{"type":"array","items":_INTENT},"expected_delta":_S,"falsifier":_S,"evidence":_SS,
    "contradictions":_SS,"parents":_SS,"uncertainty":{"type":"number"},"impact":{"type":"number"},
    "reachability":{"type":"number"},"novelty":{"type":"number"},"information_gain":{"type":"number"},"experiment_cost":{"type":"number"}})
_MATERIALIZATION=_object({"hypothesis":_S,"intent_sequence":{"type":"array","items":_INTENT},
    "calls":{"type":"array","items":_CALL},"evidence":_SS})
_BINDING=_object({"hypothesis":_S,"campaign":_S,"role":{"type":"string","enum":["witness","control","replay","impact"]},
    "related":_nullable(_S),"materialization":_nullable(_S),"impact":_nullable(_S)})
_RESEARCH_SCHEMA=_object({"op":{"type":"string","enum":["operators","protocol","hypothesis","materialize","sequence_variants"]},
    "fragment":_nullable(_FRAGMENT),"hypothesis":_nullable(_HYPOTHESIS),"hypothesis_id":_nullable(_S),"materialization":_nullable(_MATERIALIZATION)})
_EXPERIMENT_SCHEMA=_object({"op":{"type":"string","enum":["bind","list","inspect","bundle","replay"]},
    "binding":_nullable(_BINDING),"id":_nullable(_S)})
_CAMPAIGN_SCHEMA=_object({"op":{"type":"string","enum":["status","frontier","events"]},
    "slots":_nullable({"type":"integer"}),"limit":_nullable({"type":"integer"})})

SECURITY_RESEARCH_TOOL=DomainTool("security_research",
    "Submit source-grounded protocol fragments, hypotheses and intent-to-EVM materializations. The host assigns identities; callers cannot set finding status, validation, provenance, control or replay state.",
    research_tool,False,_RESEARCH_SCHEMA)
SECURITY_EXPERIMENT_TOOL=DomainTool("security_experiment",
    "Bind a verified campaign, export a content-addressed witness bundle, or execute it in a fresh descendant worker. The host verifies ownership, baseline, source integrity, exact native witness and worker independence.",
    experiment_tool,False,_EXPERIMENT_SCHEMA)
SECURITY_CAMPAIGN_TOOL=DomainTool("security_campaign",
    "Read the host-derived security status, lineage-scoped frontier or security events. Blind workers cannot read sibling records.",
    campaign_tool,True,_CAMPAIGN_SCHEMA)


def activate(config, purpose: str = "selected"):
    data = config.model_dump()
    requested_mode = data["mode"]
    data["cartridge"] = "security"
    data["security"]["full_review"] = purpose == "audit" or data["security"].get("full_review", False)
    profile = data["security"].get("profile", "deep")
    settings = PROFILES[profile]
    if settings:
        data["rsa"].update(settings)
        data["rsa"]["max_population"] = max(data["rsa"]["max_population"], settings["population"])
        data["rsa"]["min_generations"] = min(2, settings["generations"])
        data["rsa"]["blind"] = min(max(1, settings["population"] // 4), settings["population"] - 1)
        data["rsa"]["schedule"] = "generational"
    data["mode"] = (requested_mode if requested_mode in ("deep", "extreme", "rsa")
                    else "adaptive" if profile != "benchmark" else "rsa")
    data["policy"]["kind"] = "contextual_v9" if profile != "benchmark" else "classic"
    data["selection"]["result_policy"] = "discoveries"
    data["verify"]["enabled"] = True
    data["verify"]["adversarial"] = True
    from ..config import Config
    return Config.model_validate(data)


def initialize(store, config, root, *, execution: str, last_investigation=None):
    if execution != "investigation":
        return
    from ..coverage import pin_scope
    from ..project_memory import pin_catalog
    pin_scope(store, config, store.meta("baseline"))
    pin_catalog(store, last_investigation, root)
    if config.study is not None:
        from ..study import pin
        pin(store, config)
    effective = {"population": config.rsa.population, "parents": config.rsa.parents,
                 "generations": config.rsa.generations, "seed": config.rsa.seed,
                 "adaptive": config.rsa.adaptive}
    store.set_meta("security/campaign/config", {"profile": config.security.profile,
        "requested": config.security.profile, "effective": effective,
        "phase_budget":config.security.phase_budget,
        "minority_reserve_fraction":config.security.minority_reserve_fraction,
        "sequence_beam_width":config.security.sequence_beam_width,
        "sequence_max_depth":config.security.sequence_max_depth,
        "independent_replays":config.security.independent_replays,
        "mechanism": "V13 canonical security ledger plus host-derived evidence reducer"})
    store.event("security.audit.started", profile=config.security.profile,
        phase_budget=config.security.phase_budget,independent_replays=config.security.independent_replays,**effective)


def create_cartridge() -> Cartridge:
    from ..experiments import campaign
    from ..predicate_logic import predicate_tool
    from ..property_lab import GUIDANCE, check, record
    from ..research import query as research_query
    from ..security_graph import query as graph_query
    from ..security_methodology import GUIDANCE_V6
    from ..security_scale import tool as security_scale_tool
    tools = (
        DomainTool("research_query", "Read-only source navigation over the pinned workspace. Indexes are not proof.", research_query),
        DomainTool("research_record", "Record typed source-linked properties, findings and reproductions.", record, False),
        DomainTool("property_check", "Evaluate a declared property relation over complete captured command output.", check),
        DomainTool("protocol_graph", "Compiler-bound graph, semantic targets, data flow, candidates and scaling lanes.", graph_query),
        DomainTool("experiment", "Managed local experiment and replay with durable manifests.", campaign, False),
        DomainTool("predicate_relation", "Restricted solver-backed relation over explicit typed predicates.", predicate_tool, False),
        DomainTool("security_scale", "Compiler-grounded plans and paired Foundry harness execution.", security_scale_tool, False),
        SECURITY_RESEARCH_TOOL,SECURITY_EXPERIMENT_TOOL,SECURITY_CAMPAIGN_TOOL)
    guidance = ("Operate the optional smart-contract vulnerability-discovery cartridge. Build a source-grounded protocol "
        "model before hunting. Treat the protocol as interacting state machines and reconcile assets, liabilities, shares, "
        "authorization bindings and transient callback states. Use security_research(op=operators), record source-grounded "
        "falsifiable hypotheses, and seek the shortest distinguishing experiment. Explore independent accounting, numeric, identity, "
        "lifecycle, temporal, authorization, composition and governance lanes, then recursively recombine useful fragments. "
        "Consensus is prioritization, never proof. Promote only after an executable witness, causal negative control and "
        "independent replay. Models can request evidence bindings but cannot set promotion state. Never retrieve known incident answers during blind evaluation. Use only authorized local source "
        "and local/historical forks; never broadcast transactions or interact with live funds. " + GUIDANCE + "\n" + GUIDANCE_V6)
    verification = ("Challenge reachability, attacker prerequisites, sequence feasibility, units, repayment, fees, liquidity, "
        "negative controls and impact. Static analyzer output and model agreement are hints, not independent evidence.")
    return Cartridge("security", guidance, verification, tools,
        aliases=("solidity", "smart_contract_security"),
        capabilities=frozenset({"security_review", "project_history", "discoveries", "property_progress",
                                "semantic_views", "review_v8", "specialized_tui"}),
        commands=(CommandSpec("/audit", "Start an authorized smart-contract vulnerability hunt"),
            CommandSpec("/audit-profile", "Choose quick, deep, maximum, benchmark or custom security scaling"),
            CommandSpec("/protocol", "Inspect the protocol model", "protocol"),
            CommandSpec("/properties", "Inspect source-linked security properties", "properties"),
            CommandSpec("/research", "Inspect the pinned source index", "research"),
            CommandSpec("/review_v8", "Inspect source-linked hypothesis inventory", "review_v8"),
            CommandSpec("/coverage", "Inspect source and property coverage", "coverage"),
            CommandSpec("/hypotheses", "Inspect active vulnerability hypotheses", "hypotheses"),
            CommandSpec("/experiments", "Inspect materializations, controls and replays", "experiments"),
            CommandSpec("/findings", "Inspect controlled, replayed and reportable findings", "findings"),
            CommandSpec("/evidence", "Inspect pinned evidence", "evidence"),
            CommandSpec("/semantics", "Inspect compiler-bound semantic targets", "semantics")),
        views=("hunt", "audit", "protocol", "hypotheses", "experiments", "findings", "semantics"), activate_hook=activate,
        initialize_hook=initialize, inspector_hook=inspect)

