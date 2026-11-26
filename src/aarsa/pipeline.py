"""Experimental bounded, overlapping-generation RSA.

Unlike the default barriered adaptive controller, this is a fixed-width
scheduling experiment. A child can start from a verified subset of completed
parents while slower siblings are still running. No child sees in-flight work.
"""
from __future__ import annotations
import asyncio
import random
from .evolution import eligible,retrieve_archive,memory_index
from .population import select_parents,archive_update
from .scheduler import plan_worker

async def evolve(store,cfg,budget,agent,verifier,task,history,steering,worker_providers,reviews,state):
    n=cfg.rsa.population;last=cfg.rsa.generations;committed=state['generation'];archive=[store.candidate(x) for x in state['archive']]
    completed={(c.generation,c.slot):c for c in store.candidates()};active={};started=set();reason=None
    async def gate(c):
        if cfg.verify.enabled and eligible(c,reviews.get(c.id)) and (c.id not in reviews or reviews[c.id].applicability_status=='unknown'):
            if budget.remaining()<=0:return
            r=await verifier.review(c,task,adversarial=False);reviews[c.id]=r;store.set_meta('review/'+c.id,r.model_dump())
    def population(g):return sorted([c for (gg,_),c in completed.items() if gg==g],key=lambda c:c.slot)
    def ready_pool(g):
        return [c for c in population(g-1) if eligible(c,reviews.get(c.id)) and (not cfg.verify.enabled or c.id in reviews and reviews[c.id].applicability_status=='pass')]
    def commit_ready():
        nonlocal committed,archive,state
        while committed<last and len(population(committed+1))==n:
            committed+=1;pop=population(committed)
            archive=archive_update(archive,pop,reviews) if cfg.rsa.archive else []
            state=dict(generation=committed,population=[c.id for c in pop],archive=[c.id for c in archive],reviews=[r.model_dump() for r in reviews.values()],width=n,stale=0,signals=[],schedule='pipelined')
            store.checkpoint(state,pop)
    # Completed rows can include work ahead of the last fully committed round.
    # Replay gates before reuse; failed rows are not eligible parents.
    for c in completed.values():
        if c.generation>committed:await gate(c)
    commit_ready()
    try:
        while True:
            dispatched=False
            # Bounded live rollouts; inference also respects the global and
            # endpoint semaphores. Dispatch oldest ready slot first.
            for g in range(committed+1,last+1):
                if not budget.can_call() or len(active)>=cfg.budget.concurrency:break
                pool=ready_pool(g)
                prev_done=g==1 or len(population(g-1))==n
                if g>1 and len(pool)<cfg.rsa.parents and not prev_done:continue
                for slot in range(n):
                    if not budget.can_call() or len(active)>=cfg.budget.concurrency:break
                    if (g,slot) in completed or (g,slot) in active.values():continue
                    if g not in started:
                        store.event('generation.started',generation=g,width=n,parents=cfg.rsa.parents,pipelined=True);started.add(g)
                        for c in population(g):store.event('worker.recovered',worker=c.id,generation=g,slot=c.slot,status=c.status,parents=c.parents,blind=c.blind,hypotheses=len(c.hypotheses))
                    rng=random.Random(cfg.rsa.seed+g*100003+slot)
                    blind=g>1 and (slot>=n-cfg.rsa.blind or not pool)
                    parents=[] if blind else select_parents(pool,cfg.rsa.parents,rng,cfg.rsa.diversity)
                    extra=[] if blind or not cfg.rsa.archive else retrieve_archive([x for x in archive if x.generation<g and eligible(x,reviews.get(x.id))],parents,None,rng)
                    plan=plan_worker(cfg,slot,n,blind,None,g)
                    t=asyncio.create_task(agent.rollout(task,g,slot,parents,extra,blind,history,steering,reviews,plan=plan,worker_provider=worker_providers[slot%len(worker_providers)]));active[t]=(g,slot);dispatched=True
            if not active:break
            done,_=await asyncio.wait(active,return_when=asyncio.FIRST_COMPLETED)
            for t in sorted(done,key=lambda t:active[t]):
                key=active.pop(t);c=t.result();await gate(c);completed[key]=c
            commit_ready()
        reason='generation_limit' if committed>=last else 'budget_exhausted' if not budget.can_call() else 'pipeline_no_ready_slots'
        if cfg.rsa.archive:store.set_meta('discovery_memory',memory_index(list(completed.values()),reviews))
        store.event('controller.decision',generation=committed,next_width=n,reason=reason,new_signals=0,resolved=0,unresolved=False,pipelined=True)
        return committed,reason
    except BaseException:
        for t in active:
            if not t.done():t.cancel()
        await asyncio.gather(*active,return_exceptions=True);raise
