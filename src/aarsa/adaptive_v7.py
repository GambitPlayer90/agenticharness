"""Continuous V7 policy dispatch, using the original rollout/verification APIs."""
from __future__ import annotations
import asyncio
from collections import Counter
import time
import uuid
from .adaptive_v6 import provider_key
from .contextual_policy import ContextualPolicy, charge_cost, remaining_projection
from .investigation_v7 import behavior_archive, empty_ledger, frontier, measure, observation, identity
from .metareasoning import Outcome
from .evolution import eligible, memory_index
from .scheduler import WorkPlan
from .schema import Review


async def evolve(store, cfg, budget, agent, verifier, task, history, steering, worker_providers, reviews, state):
    from .calibration import CalibrationRegistry, baseline_identity, effective_rows
    training = []
    if cfg.policy.transfer_dataset and not cfg.offline:
        training = CalibrationRegistry(store.path.parent).load(cfg.policy.transfer_dataset, store.path.name, baseline_identity(store), cfg.cartridge)
    v81 = cfg.policy.kind in ('contextual_v81','contextual_v9')
    v8 = cfg.policy.kind in ('contextual_v8','contextual_v81','contextual_v9')
    if v8:
        from .investigation_v8 import measure as measure_feedback, revisit_key
    else:
        measure_feedback = measure
        revisit_key = lambda action: action.id
    from .policy_state import load as load_policy_state, save as save_policy_state
    durable = load_policy_state(store, empty_ledger)
    progress = durable.progress
    records = durable.outcomes
    policy = ContextualPolicy(cfg.policy, cfg.rsa.seed, progress, [*training, *effective_rows(store)])
    pool = store.candidates()
    observations = durable.observations
    ledger = durable.ledger
    gates = durable.gates
    attempts = Counter(durable.attempts)
    pending = durable.pending
    providers = {provider_key(p): p for p in worker_providers}
    step = max(durable.dispatch_sequence, max((c.generation for c in pool), default=0))
    limit = min(cfg.policy.max_rollouts or cfg.rsa.generations * cfg.rsa.population, cfg.rsa.generations * cfg.rsa.max_population)
    active = {}

    def save():
        with store.transaction():
            save_policy_state(store, {'schema_version':1,'progress':progress,'observations':observations,
                'ledger':ledger,'gates':gates,'pending':pending,'outcomes':records,
                'attempts':dict(attempts),'dispatch_sequence':step})

    def finalize(action, context, unlock, c, elapsed):
        o = observation(store, c, reviews.get(c.id)); observations[c.id] = o
        feedback = measure_feedback(o, ledger)
        # A source gate is satisfied by an exact target observation, not by the
        # model's declaration of success or by an unrelated novel observation.
        gate_satisfied = False
        if unlock and o['eligible'] and (not cfg.verify.enabled or (reviews.get(c.id) and reviews[c.id].integrity_status == 'pass' and reviews[c.id].applicability_status == 'pass')):
            if any(unlock == 'source:' + identity(path) for path in o['spans']):
                gates[unlock] = c.id
                gate_satisfied = True
        if unlock:
            feedback["gate_satisfied"] = gate_satisfied
        r = reviews.get(c.id)
        label = 'unknown'; source = 'unlabelled'
        if cfg.cartridge not in ('security', 'solidity') and r and r.oracle_protected and r.integrity_status == 'pass' and r.applicability_status == 'pass' and r.oracle_status in ('pass', 'fail'):
            label = 'success' if r.oracle_pass else 'failure'; source = 'protected_oracle'
        outcome = Outcome(action_id=action.id, label=label, label_source=source, cost=charge_cost(store, c.id, elapsed), candidate=c.id, evidence=tuple(c.evidence), observation=c.status)
        row = {'action': action.model_dump(mode='json'), 'outcome': outcome.model_dump(mode='json')}
        rec = row | {'context': list(context), 'progress': feedback}
        records.append(row); progress.append(rec); policy.observe(rec)
        if cfg.cartridge=='security':
            from .security.scheduler import record_progress
            record_progress(store,c.id,action,feedback['score'])
        pending.pop(c.id, None)
        save()
        store.event('policy.outcome', **rec)

    async def verify(c, adversarial=False, bundle_digest=None):
        if cfg.verify.enabled and budget.remaining() > 0 and eligible(c, reviews.get(c.id)):
            r = await verifier.review(c, task, adversarial=adversarial,v13_bundle_digest=bundle_digest)
            reviews[c.id] = r; store.set_meta('review/' + c.id, r.model_dump())

    async def work(p, g, worker):
        action = p.action
        parents = [store.candidate(x) for x in action.parents]
        started = time.monotonic()
        direction = action.target
        operator = action.operator
        if operator == 'orchestrate':
            from .orchestration import SYSTEM, validate_action
            from .context import compile_prompt, parse_object, compact_parent, parent_packet
            from .providers import call
            from .tokens import context_limits
            from .budget import BudgetExhausted
            pvd=providers[action.provider]
            try:
                prompt,_=compile_prompt({'role':'orchestrator','task':task,'candidates':[compact_parent(parent_packet(c),task,3) for c in parents],'remaining':budget.headroom(),'max_parents':cfg.rsa.parents},[],*context_limits(cfg,pvd.config),SYSTEM,estimate=budget.estimate(pvd.config))
                res=await call(pvd,budget,'orchestrator/'+worker,SYSTEM,prompt,min(1024,cfg.budget.output_tokens))
                op,selected,accepted,direction=validate_action(parse_object(res.text),parents,cfg.rsa.parents)
                if accepted:
                    # An ODSA acceptance is a request for challenge, not an
                    # early stop, particularly for a multi-finding audit.
                    parents=[accepted];operator='verify';direction='Independently challenge the proposed acceptance. '+direction
                else:
                    parents=selected;operator='recombine' if op=='compare' else 'discover'
                store.event('odsa.action',worker=worker,action=op,parents=[c.id for c in parents],direction=direction)
            except (BudgetExhausted,ValueError,RuntimeError,TypeError,KeyError):
                parents=[];operator='discover';direction='Independent investigation; orchestration could not produce a valid plan.'
                store.event('odsa.fallback',worker=worker)
        plan = WorkPlan(operator, p.turns or cfg.context.max_turns, cfg.context.max_actions,
                        cfg.budget.role_output_tokens.get('worker', cfg.budget.output_tokens), cfg.context.max_tokens, direction)
        c = await agent.rollout(task, g, 0, parents, [], operator == 'discover', history, steering, reviews,
                                focus=direction, plan=plan, worker_provider=providers[action.provider], worker_id=worker)
        review_target=action.review_target
        if cfg.cartridge=='security' and review_target is None:
            try:
                from .security import ledger as security_ledger
                for projection in security_ledger.hypotheses(store,worker=c.id):
                    raw=security_ledger.record(store,projection.id)
                    review_target=next((b['bundle_digest'] for b in security_ledger.support_bundles(store,raw,worker=c.id)
                        if set(b['evidence_ids'])<=set(c.evidence)
                        and security_ledger.bundle_review_state(store,projection.id,b['bundle_digest'],worker=c.id)!='supported'),None)
                    if review_target:break
            except (ImportError,KeyError,ValueError,TypeError,AttributeError):review_target=None
        await verify(c, adversarial=operator == 'verify' or review_target is not None,bundle_digest=review_target)
        return c, time.monotonic() - started

    def checkpoint():
        archive = behavior_archive(pool, observations, reviews) if (not v8 or cfg.rsa.archive) else {}
        store.set_meta('v6/archive', archive)
        if cfg.rsa.archive:
            store.set_meta('discovery_memory', memory_index(pool, reviews))
        store.checkpoint(dict(generation=step, population=[c.id for c in pool[-cfg.rsa.max_population:]], archive=[],
                              reviews=[r.model_dump() for r in reviews.values()], width=len(active) or 1, stale=0, signals=[], schedule='v9_semantic_portfolio' if cfg.policy.kind=='contextual_v9' else 'v81_portfolio' if v81 else 'v8_contextual' if v8 else 'v7_contextual'), [])
        return archive

    try:
        # Recovery: a completed candidate saved just before cancellation gets
        # its missing outcome once. Interrupted rollouts with no candidate are
        # not failures; their durable charges remain in Budget.
        from .metareasoning import InvestigationAction
        by_id = {c.id: c for c in pool}
        for worker, row in list(pending.items()):
            c = by_id.get(worker)
            if c:
                if c.id not in reviews:
                    await verify(c)
                finalize(InvestigationAction.model_validate(row['action']), row['context'], row.get('unlock'), c, 0.)
            else:
                pending.pop(worker, None); store.event('policy.interrupted_dispatch', worker=worker, sequence=row['sequence'])
        for c in pool:
            if c.id not in observations:
                if c.id not in reviews:
                    await verify(c)
                o = observation(store, c, reviews.get(c.id)); observations[c.id] = o; measure_feedback(o, ledger)
        save(); archive = checkpoint()
        while True:
            while step < limit and len(active) < cfg.budget.concurrency and budget.can_call('worker'):
                actions = frontier(store, cfg, pool, reviews, list(providers.values()), archive, ledger, gates, attempts, step + 1)
                if cfg.cartridge=='security':
                    from .security.scheduler import filter_actions,phase_for
                    leases={}
                    for active_proposal,active_worker in active.values():
                        spent=charge_cost(store,active_worker);planned=active_proposal.action.cost
                        leases[active_worker]={'phase':phase_for(active_proposal.action),
                            'calls':max(0,planned.calls-spent.calls),'tokens':max(0,planned.tokens-spent.tokens),
                            'dollars':max(0.,planned.dollars-spent.dollars)}
                    actions=filter_actions(store,cfg,actions,budget=budget,leases=leases)
                if not budget.can_call('orchestrator') or sum(r['action']['operator']=='orchestrate' for r in progress) + sum(p.action.operator=='orchestrate' for p,_ in active.values()) >= cfg.rsa.orchestration_steps:
                    actions=[a for a in actions if a.action.operator!='orchestrate']
                if len(progress)>=3 and all(r['progress']['score']==0 for r in progress[-3:]):
                    # Recovery emitter: break repeated nonproductive inheritance
                    # with independent source-grounded approaches. No consensus
                    # injected into the blind prompt.
                    from .contextual_policy import Proposal
                    variants=('Trace state transitions and their readers.', 'Reconsider the specification and missing assumptions.', 'Examine another independently relevant component.')
                    for a in list(actions):
                        if a.action.operator=='discover':
                            b=a.action.model_copy(update={'target':(a.action.target+' '+variants[step%3])[:4000],'niche':a.action.niche+':recovery'})
                            actions.append(Proposal(b,a.context+('recovery',),a.dependency,a.unlock,1.4))
                head = remaining_projection(budget.headroom(), [(p.action.cost, charge_cost(store, worker)) for p, worker in active.values()])
                p, detail = policy.choose(actions, head, sequence=step + 1, available=gates, attempts=attempts,
                                          excluded=[x.id for x, _ in active.values()], active_niches=[x.action.niche for x, _ in active.values()])
                if p is None:
                    break
                step += 1; attempts[revisit_key(p.action)] += 1
                worker = f'g{step:03d}-w000-{uuid.uuid4().hex[:8]}'
                if cfg.cartridge=='security':
                    from .security.scheduler import assign
                    assign(store,worker,p.action)
                pending[worker] = {'action': p.action.model_dump(mode='json'), 'context': list(p.context), 'unlock': p.unlock, 'sequence': step}
                save(); store.event('policy.dispatch', sequence=step, action=p.action.model_dump(), worker=worker, **detail)
                t = asyncio.create_task(work(p, step, worker)); active[t] = (p, worker)
            if not active:
                break
            done, _ = await asyncio.wait(active, return_when=asyncio.FIRST_COMPLETED)
            # Stable sequence order for simultaneously available completions.
            for t in sorted(done, key=lambda t: active[t][1]):
                p, worker = active.pop(t)
                c, elapsed = t.result(); pool.append(c)
                finalize(p.action, p.context, p.unlock, c, elapsed)
            archive = checkpoint()
        reason = 'policy_rollout_limit' if step >= limit else 'budget_exhausted' if not budget.can_call('worker') else 'policy_no_feasible_action'
        checkpoint(); store.event('controller.decision', generation=step, next_width=0, reason=reason, unresolved=True, new_signals=0, resolved=0)
        return step, reason
    finally:
        for t in active:
            t.cancel()
        if active:
            await asyncio.gather(*active, return_exceptions=True)
