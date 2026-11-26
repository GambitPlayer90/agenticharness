"""Continuous policy dispatch over the existing isolated rollout/verification API."""
from __future__ import annotations
import asyncio,time,uuid
from collections import Counter
from .metareasoning import InvestigationAction,Cost,Outcome,BayesianPolicy
from .semantic_archive import niche_records,structural_id
from .evolution import eligible,memory_index
from .scheduler import WorkPlan
from .store import digest,dumps
from .contextual_policy import charge_cost,remaining_projection

def provider_key(p):
    c=p.config
    return digest(dumps([c.kind,c.base_url,c.model,c.reasoning_effort]).encode())[:24]

def cost_for(cfg,p):
    c=p.config;tokens=cfg.context.initial_tokens+cfg.budget.output_tokens
    dollars=(cfg.context.initial_tokens*(c.input_price_per_million or 0)+cfg.budget.output_tokens*(c.output_price_per_million or 0))/1e6
    return Cost(calls=1,tokens=tokens,dollars=dollars)

def propose(store,cfg,pool,reviews,providers,archive):
    ready=[c for c in pool if eligible(c,reviews.get(c.id)) and (not cfg.verify.enabled or (c.id in reviews and reviews[c.id].integrity_status=='pass' and reviews[c.id].applicability_status=='pass'))]
    domain=cfg.cartridge;actions=[]
    paths=(store.meta('audit_scope',{}) or {}).get('paths',[])
    for p in providers:
        pk=provider_key(p);cost=cost_for(cfg,p)
        for target in (paths or ['Independent exploration of the original task','Independent alternative interpretation of the task']):
            actions.append(InvestigationAction(operator='discover',target=target,provider=pk,domain=domain,cost=cost,niche='discover:'+target,produces=('discovery',)))
        for c in ready[-cfg.rsa.max_population:]:
            for question in (c.open_questions+[h.claim for h in c.hypotheses if h.status=='open'])[:3]:
                actions.append(InvestigationAction(operator='refine',target=question[:4000],parents=(c.id,),provider=pk,domain=domain,cost=cost,niche='question:'+structural_id(question),prerequisites=('candidate:'+c.id,)))
            for h in [h for h in c.hypotheses if h.status=='supported'][:2]:
                actions.append(InvestigationAction(operator='verify',target=('Independently test the assumptions and evidence for: '+h.claim)[:4000],parents=(c.id,),provider=pk,domain=domain,cost=cost,niche='verify:'+structural_id(h.claim),prerequisites=('candidate:'+c.id,)))
        selected=[];by_id={c.id:c for c in ready}
        for cell in archive.values():
            for row in cell:
                cid=row['candidate']
                if cid in by_id and cid not in selected:selected.append(cid);break
        for c in reversed(ready):
            if c.id not in selected:selected.append(c.id)
        if len(selected)>=2 and cfg.rsa.parents>=2:
            parents=tuple(selected[:cfg.rsa.parents]);actions.append(InvestigationAction(operator='recombine',target='Reconcile complementary observations and test their compatibility; preserve dissent.',parents=parents,provider=pk,domain=domain,cost=cost,niche='composition'))
    return actions

async def evolve(store,cfg,budget,agent,verifier,task,history,steering,worker_providers,reviews,state):
    from .calibration import CalibrationRegistry,baseline_identity,effective_rows
    records=store.meta('v6/outcomes',[]);training=[]
    if cfg.policy.transfer_dataset and not cfg.offline:
        training=CalibrationRegistry(store.path.parent).load(cfg.policy.transfer_dataset,store.path.name,baseline_identity(store),cfg.cartridge)
    policy=BayesianPolicy(cfg.policy,[*training,*effective_rows(store)]);store.event('policy.training_loaded',dataset=cfg.policy.transfer_dataset,records=len(training));pool=store.candidates();active={};providers={provider_key(p):p for p in worker_providers};attempts=Counter(store.meta('v6/attempts',{}))
    step=max(store.meta('v6/dispatch_sequence',0),max((c.generation for c in pool),default=0));limit=min(cfg.policy.max_rollouts or cfg.rsa.generations*cfg.rsa.population,cfg.rsa.generations*cfg.rsa.max_population)
    archive=niche_records(store,pool,reviews)
    def commit():
        store.set_meta('v6/archive',archive);store.set_meta('v6/outcomes',records);store.set_meta('v6/attempts',dict(attempts))
        if cfg.rsa.archive:store.set_meta('discovery_memory',memory_index(pool,reviews))
        store.checkpoint(dict(generation=step,population=[c.id for c in pool[-cfg.rsa.max_population:]],archive=[],reviews=[r.model_dump() for r in reviews.values()],width=len(active) or 1,stale=0,signals=[],schedule='v6_'+cfg.policy.kind),[])
    async def work(action,g,worker):
        p=providers[action.provider];parents=[store.candidate(x) for x in action.parents];blind=action.operator=='discover'
        plan=WorkPlan(action.operator,cfg.context.max_turns,cfg.context.max_actions,cfg.budget.role_output_tokens.get('worker',cfg.budget.output_tokens),cfg.context.max_tokens,action.target)
        started=time.monotonic();c=await agent.rollout(task,g,0,parents,[],blind,history,steering,reviews,focus=action.target,plan=plan,worker_provider=p,worker_id=worker)
        if cfg.verify.enabled and budget.remaining()>0 and eligible(c,reviews.get(c.id)):
            r=await verifier.review(c,task,adversarial=False);reviews[c.id]=r;store.set_meta('review/'+c.id,r.model_dump())
        r=reviews.get(c.id);label='unknown';source='unlabelled'
        if cfg.cartridge not in ('security','solidity') and r and r.oracle_protected and r.integrity_status=='pass' and r.applicability_status=='pass' and r.oracle_status in ('pass','fail'):
            label='success' if r.oracle_status=='pass' else 'failure';source='protected_oracle'
        cost=charge_cost(store,c.id,time.monotonic()-started)
        return c,Outcome(action_id=action.id,label=label,label_source=source,cost=cost,candidate=c.id,evidence=tuple(c.evidence),observation=c.status)
    try:
        for c in pool:
            if cfg.verify.enabled and c.id not in reviews and budget.remaining()>0 and eligible(c,None):
                r=await verifier.review(c,task,adversarial=False);reviews[c.id]=r;store.set_meta('review/'+c.id,r.model_dump())
        while True:
            while step<limit and len(active)<cfg.budget.concurrency and budget.can_call('worker'):
                actions=propose(store,cfg,pool,reviews,list(providers.values()),archive)
                head=remaining_projection(budget.headroom(),[(a.cost,charge_cost(store,w)) for a,w in active.values()])
                action,detail=policy.choose(actions,head,available=['candidate:'+c.id for c in pool],excluded=[a.id for a,w in active.values()],attempts=attempts,active_niches=[a.niche for a,w in active.values()])
                if action is None:break
                step+=1;attempts[action.id]+=1;store.set_meta('v6/dispatch_sequence',step);store.set_meta('v6/attempts',dict(attempts));store.event('policy.dispatch',sequence=step,action=action.model_dump(),**detail)
                worker=f"g{step:03d}-w000-{uuid.uuid4().hex[:8]}"
                t=asyncio.create_task(work(action,step,worker));active[t]=(action,worker)
            if not active:break
            done,_=await asyncio.wait(active,return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                action,_=active.pop(t);c,outcome=t.result();pool.append(c);policy.observe(action,outcome);row={'action':action.model_dump(mode='json'),'outcome':outcome.model_dump(mode='json')};records.append(row);store.set_meta('v6/outcomes',records);store.event('policy.outcome',**row)
            archive=niche_records(store,pool,reviews);commit()
        reason='policy_rollout_limit' if step>=limit else 'budget_exhausted' if not budget.can_call('worker') else 'policy_no_feasible_action'
        commit();store.event('controller.decision',generation=step,next_width=0,reason=reason,new_signals=0,resolved=0,unresolved=True)
        return step,reason
    finally:
        for t in active:t.cancel()
        if active:await asyncio.gather(*active,return_exceptions=True)
