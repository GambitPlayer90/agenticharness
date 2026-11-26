"""Host-side V13 security scheduling policy extensions."""
from __future__ import annotations

from .adaptive import plateau
from . import ledger


def phase_for(action) -> str:
    if action.operator=='orchestrate':return 'model'
    if action.operator=='verify':
        return 'validation' if str(action.niche).startswith('security-review:') else 'falsification'
    if str(action.niche).startswith(('campaign:','security-review:')):return 'experiments'
    if action.operator in ('refine','recombine'):return 'exploration'
    return 'model' if str(action.niche).startswith('discover:') else 'exploration'


def assign(store, worker: str, action) -> str:
    phase=phase_for(action);store.set_meta('security/worker_phase/'+worker,phase)
    store.event('security.phase.assigned',worker=worker,phase=phase,niche=action.niche,operator=action.operator)
    return phase


def record_progress(store, worker: str, action, score: float) -> None:
    value=max(0.,min(1.,float(score)))
    ledger.append(store,'yield',worker,{'family':action.niche,'phase':phase_for(action),'value':value,'host_derived':True})


def plateau_families(store,cfg) -> set[str]:
    grouped={}
    for row in ledger.all_records(store,kinds={'yield'}):grouped.setdefault(row.get('family','global'),[]).append(float(row.get('value',0)))
    return {family for family,values in grouped.items() if plateau(values,cfg.security.plateau_window,cfg.security.plateau_epsilon)}


def _cost_with_review(action):
    from ..metareasoning import Cost
    cost=action.cost
    if action.operator!='verify':return cost
    calls=max(1,cost.calls);per_tokens=max(1,cost.tokens//calls);per_dollars=cost.dollars/calls
    return Cost(calls=cost.calls+1,tokens=cost.tokens+per_tokens,dollars=cost.dollars+per_dollars,seconds=cost.seconds)


def filter_actions(store,cfg,actions,*,budget=None,leases=None):
    if cfg.cartridge!='security':return actions
    stopped=plateau_families(store,cfg)
    result=[p for p in actions if p.action.niche not in stopped or p.action.operator=='verify'] if stopped else list(actions)
    if stopped:store.event('security.plateau.applied',families=sorted(stopped),removed=len(actions)-len(result))
    # Protect a configured fraction of least-observed niches by increasing only
    # their scheduling importance. This changes allocation, never correctness.
    if cfg.policy.kind=='contextual_v9' and budget is not None:
        from ..contextual_policy import Proposal
        from ..metareasoning import Cost
        admitted=[];exhausted=set()
        for proposal in result:
            phase=phase_for(proposal.action);full=_cost_with_review(proposal.action)
            full_action=proposal.action.model_copy(update={'cost':full})
            full_proposal=Proposal(full_action,proposal.context,proposal.dependency,proposal.unlock,proposal.importance,proposal.turns)
            role_ok=(proposal.action.operator!='verify' or budget.can_call('review')) and (proposal.action.operator!='orchestrate' or budget.can_call('orchestrator'))
            if role_ok and budget.can_reserve_phase(phase,full,leases=leases):
                admitted.append(full_proposal);continue
            minimum_calls=2 if proposal.action.operator in ('verify','orchestrate') else 1
            per_tokens=max(1,full.tokens//max(1,full.calls));per_dollars=full.dollars/max(1,full.calls)
            minimum=Cost(calls=minimum_calls,tokens=per_tokens*minimum_calls,dollars=per_dollars*minimum_calls,seconds=full.seconds)
            if role_ok and budget.can_reserve_phase(phase,minimum,leases=leases):
                admitted.append(Proposal(proposal.action.model_copy(update={'cost':minimum}),proposal.context,
                    proposal.dependency,proposal.unlock,proposal.importance,1));continue
            exhausted.add(phase)
        result=admitted
        announced=set(store.meta('security/phase_exhausted_announced',[]));fresh=exhausted-announced
        for phase in sorted(fresh):store.event('security.phase.exhausted',phase=phase)
        if fresh:store.set_meta('security/phase_exhausted_announced',sorted(announced|fresh))
    attempts={}
    for row in ledger.all_records(store,kinds={'yield'}):attempts[row.get('family','global')]=attempts.get(row.get('family','global'),0)+1
    reserve=max(0,min(len(result),round(len(result)*cfg.security.minority_reserve_fraction)))
    protected={p.id for p in sorted(result,key=lambda p:(attempts.get(p.action.niche,0),p.action.niche,p.id))[:reserve]}
    if protected:
        from ..contextual_policy import Proposal
        result=[Proposal(p.action,p.context,p.dependency,p.unlock,p.importance*1.35,p.turns) if p.id in protected else p for p in result]
        store.event('security.minority_reserve',fraction=cfg.security.minority_reserve_fraction,protected=len(protected))
    return result

