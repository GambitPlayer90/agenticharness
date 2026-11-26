from __future__ import annotations
import asyncio
import json
import random
import time
from pathlib import Path
from types import SimpleNamespace
import httpx
import pytest
from aarsa.config import Config, ProviderConfig, RSAConfig, BudgetConfig, with_mode
from aarsa.schema import Candidate, Hypothesis, Review
from aarsa.store import Store
from aarsa.engine import Engine, new_session
from aarsa.providers import DemoProvider, Completion, HTTPProvider, call
from aarsa.budget import Budget, BudgetExhausted
from aarsa.population import rank, progress, allocate, select_parents
from aarsa.selection import select, shortlist
from aarsa.runtime import ThreadedSessionController
from aarsa.workspace import Workspace
from aarsa.benchmark import strategy
from aarsa.dashboard import DashboardState

@pytest.fixture
def setup(tmp_path):
    root=tmp_path/'root'; root.mkdir(); (root/'sample.txt').write_text('original')
    cfg=Config(provider=ProviderConfig(kind='demo',model='fixture'),rsa=RSAConfig(population=3,parents=2,blind=1,max_population=4,generations=3,min_generations=2),budget=BudgetConfig(calls=100,tokens=1_000_000,seconds=30,output_tokens=512))
    return root,tmp_path/'home',cfg

def candidate(id,slot=0,**kw):
    return Candidate(id=id,generation=1,slot=slot,parents=[],blind=False,status='complete',**kw)

def test_unknown_not_penalized_and_failed_gate():
    a=candidate('a',answer='A strong solution',open_questions=['honest caveat']); b=candidate('b',1,answer='A weak solution')
    assert rank(a,None)==rank(b,Review(candidate='b',integrity_status='pass',integrity_ok=True,replay_status='pass',replay_ok=True))
    assert rank(a,None)>rank(b,Review(candidate='b',integrity_status='fail'))
    assert rank(a,None)>rank(b,Review(candidate='b',oracle_status='fail'))

@pytest.mark.asyncio
@pytest.mark.parametrize('bias',[False,True])
async def test_reversed_order_judging(setup,bias):
    root,home,cfg=setup; s=new_session(home,'choose the best',cfg,root); b=Budget(s,cfg.budget)
    class Judge(DemoProvider):
        async def complete(self,system,prompt,max_tokens,timeout):
            d=json.loads(prompt); assert d['role']=='compare'
            winner='A' if bias or d['A']['candidate']['id']=='good' else 'B'
            return Completion(json.dumps({'winner':winner,'reason':'fixture'}),10,10)
    class Verify:
        workspace=Workspace(s,cfg.tools)
        async def review(self,c,task):return Review(candidate=c.id,integrity_ok=True,integrity_status='pass',replay_status='pass',replay_ok=True,oracle_status='not_configured')
    good=candidate('good',1,answer='correct'); bad=candidate('bad',0,answer='wrong')
    try:
        winner,_,audit=await select([bad,good],{},Verify(),Judge(cfg.provider),b,cfg,'choose',s)
        assert len(audit['comparisons'])==1 and b.store.usage()['calls']==2
        assert audit['balanced_comparison']
        if bias:
            assert not audit['comparisons'][0]['agreed'] and audit['points']=={'good':0,'bad':0}
        else: assert winner.id=='good' and audit['comparisons'][0]['agreed']
    finally:s.close()

@pytest.mark.asyncio
async def test_final_verification_reranks(setup):
    root,home,cfg=setup; s=new_session(home,'choose',cfg,root); b=Budget(s,cfg.budget); cfg.selection.comparative=False
    bad=candidate('bad',answer='bad',hypotheses=[Hypothesis(claim='claim',status='supported',evidence=['fake'])]); good=candidate('good',1,answer='good')
    class Verify:
        async def review(self,c,task):return Review(candidate=c.id,integrity_status='fail' if c.id=='bad' else 'pass',replay_status='pass')
    try:
        winner,_,audit=await select([bad,good],{},Verify(),DemoProvider(cfg.provider),b,cfg,'choose',s)
        assert winner.id=='good' and 'bad' in audit['excluded']
    finally:s.close()

def test_progress_ignores_unreferenced_and_aliases(setup):
    root,home,cfg=setup; s=new_session(home,'investigate',cfg,root)
    try:
        e=s.observe('w','source','sample.txt:1',b'original'); unrelated=s.observe('w','source','unrelated',b'noise')
        h=Hypothesis(claim='Withdrawal rounds incorrectly',evidence=[e.id],status='open')
        a=candidate('a',hypotheses=[h],evidence=[e.id]); one=progress([a],{},s,[],.60)
        h2=h.model_copy(update={'claim':'Withdrawal rounds incorrectly','evidence':[e.id]}); b=candidate('b',hypotheses=[h2],evidence=[e.id,unrelated.id]); two=progress([b],{},s,one['clusters'],.60)
        assert one['score']>0 and two['score']==0
        h2.status='supported'; three=progress([b],{},s,two['clusters'],.60); assert three['resolved']==0 and three['score']==0
        r=Review(candidate=b.id,integrity_status='pass',applicability_status='pass',claim_assessments=[{'claim':h2.claim,'verdict':'supported','evidence':[e.id]}])
        four=progress([b],{b.id:r},s,three['clusters'],.60); assert four['resolved']==1
    finally:s.close()

def test_targeted_sampling_and_affordability():
    pop=[candidate(str(i),i,answer=f'candidate {i}') for i in range(6)]
    for seed in range(20):
        selected=select_parents(pop,3,random.Random(seed),True,anchor='4'); assert len(set(x.id for x in selected))==3 and '4' in {x.id for x in selected}
    cfg=RSAConfig(population=4,parents=2,blind=1,max_population=8)
    width,reason,eff=allocate(cfg,4,2,0,2,1000,True,False,dict(calls=100,tokens=2500,dollars=None,seconds=10),2,1000)
    assert width==2 and not reason and eff>0
    assert allocate(cfg,4,2,0,2,1000,True,False,dict(calls=100,tokens=500,dollars=None,seconds=10),2,1000)[1]=='budget_exhausted'

def test_reserved_final_budget_and_explicit_context(setup):
    root,home,cfg=setup; s=new_session(home,'budget',cfg,root)
    try:
        b=Budget(s,BudgetConfig(calls=5,tokens=10000,seconds=20,output_tokens=256)); old=b.remaining(); b.protect_final(.4,8); assert b.headroom()['calls']==3 and b.remaining()<old*.7
        for _ in range(3): b.reserve('worker','task',256,cfg.provider)
        with pytest.raises(BudgetExhausted): b.reserve('worker','task',256,cfg.provider)
        b.release_final(); b.reserve('final','task',256,cfg.provider)
        with pytest.raises(BudgetExhausted,match='context'): b.reserve('final','x'*4000,256,ProviderConfig(context_window=2048))
    finally:s.close()

@pytest.mark.asyncio
async def test_retry_is_charged_and_no_retry_auth(setup):
    root,home,cfg=setup; s=new_session(home,'provider',cfg,root); p=HTTPProvider(ProviderConfig(model='custom',base_url='https://example.invalid/v1',retry_base_seconds=0,max_attempts=2)); await p.client.aclose(); calls=[]
    def handler(req):
        calls.append(req)
        return httpx.Response(429,headers={'Retry-After':'0'}) if len(calls)==1 else httpx.Response(200,json={'choices':[{'message':{'content':'{}'}}],'usage':{'prompt_tokens':2,'completion_tokens':3}})
    p.client=httpx.AsyncClient(transport=httpx.MockTransport(handler)); b=Budget(s,cfg.budget)
    try:
        assert (await call(p,b,'test','system','prompt')).text=='{}'; assert s.usage()['calls']==2 and s.usage()['estimated_calls']==1
        await p.client.aclose(); p.client=httpx.AsyncClient(transport=httpx.MockTransport(lambda req:httpx.Response(401)))
        with pytest.raises(RuntimeError,match='401'): await call(p,b,'test','system','prompt')
        assert s.usage()['calls']==3
    finally: await p.close(); s.close()

def test_benchmark_same_scale_for_adaptive_and_ablations(setup):
    _,_,cfg=setup
    assert strategy(cfg,'adaptive').rsa==cfg.rsa
    for name in ('no_archive','no_scouts','no_interventions','fixed_compute','no_review'):
        r=strategy(cfg,name).rsa
        assert (r.population,r.parents,r.generations,r.max_population)==(cfg.rsa.population,cfg.rsa.parents,cfg.rsa.generations,cfg.rsa.max_population)

@pytest.mark.asyncio
async def test_threaded_runtime_remains_responsive_during_snapshot_and_engine(setup,monkeypatch):
    root,home,cfg=setup; cfg=with_mode(cfg,'direct')
    original=Workspace.snapshot
    def slow_snapshot(self,path):time.sleep(.35); return original(self,path)
    monkeypatch.setattr(Workspace,'snapshot',slow_snapshot)
    class Slow(DemoProvider):
        async def complete(self,*args):
            # Simulate blocking native work in engine, plus slow inference.
            time.sleep(.25); await asyncio.sleep(.1); return await super().complete(*args)
    controller=ThreadedSessionController(home,root,cfg,lambda s:Engine(s,lambda p,r:Slow(p)))
    t0=time.perf_counter(); task=controller.start('inspect'); assert time.perf_counter()-t0<.1
    intervals=[]; last=time.perf_counter(); view=DashboardState()
    while not task.done():
        await asyncio.sleep(.01); now=time.perf_counter(); intervals.append(now-last); last=now
        if controller.store:
            for event in controller.store.events(view.last_seq,limit=128): view.apply(event)
    result=await task
    assert result.selected and len(intervals)>20 and max(intervals)<.20
    assert controller.store.info()['status']=='complete'; assert (await controller.inspect_async('genealogy'))[0]['status']=='complete'
    print(f'UI bridge heartbeat: {len(intervals)} samples; max {max(intervals)*1000:.1f} ms; mean {sum(intervals)/len(intervals)*1000:.1f} ms')
    controller.close()

@pytest.mark.asyncio
async def test_threaded_stop_during_snapshot_and_resume(setup,monkeypatch):
    root,home,cfg=setup; cfg=with_mode(cfg,'direct'); original=Workspace.snapshot
    def slow_snapshot(self,path):time.sleep(.15); return original(self,path)
    monkeypatch.setattr(Workspace,'snapshot',slow_snapshot)
    c=ThreadedSessionController(home,root,cfg); task=c.start('inspect'); await asyncio.sleep(.02); c.request_stop(); await c.stop()
    assert task.done() and not c.running and c.store.info()['status']=='interrupted'; sid=c.store.path.name
    result=await c.resume(sid); assert result.selected; c.close()

@pytest.mark.asyncio
async def test_threaded_stop_active_engine_and_steering(setup):
    root,home,cfg=setup; cfg=with_mode(cfg,'direct')
    class Slow(DemoProvider):
        async def complete(self,*args):await asyncio.sleep(30); return await super().complete(*args)
    c=ThreadedSessionController(home,root,cfg,lambda s:Engine(s,lambda p,r:Slow(p))); task=c.start('inspect')
    for _ in range(100):
        if c.store and c.store.usage()['calls']: break
        await asyncio.sleep(.02)
    assert c.store and c.store.usage()['calls']; c.steer('try another direction'); await asyncio.sleep(.03)
    assert c.store.meta('steering')==['try another direction']; c.request_stop(); await asyncio.wait_for(c.stop(),2)
    assert task.done() and c.store.info()['status']=='interrupted' and not list(c.store.path.glob('g*-w*-*')); c.close()

@pytest.mark.asyncio
async def test_finalist_replacement_after_observed_failure(setup):
    root,home,cfg=setup;cfg.selection.finalists=1;cfg.selection.comparative=False
    s=new_session(home,'choose',cfg,root);b=Budget(s,cfg.budget)
    bad=candidate('bad',0,answer='wrong');good=candidate('good',1,answer='correct')
    class Verify:
        async def review(self,c,task):return Review(candidate=c.id,integrity_status='fail' if c.id=='bad' else 'pass',replay_status='pass')
    try:
        winner,_,audit=await select([bad,good],{},Verify(),DemoProvider(cfg.provider),b,cfg,'choose',s)
        assert winner.id=='good' and audit['shortlist']==['bad','good'] and 'bad' in audit['excluded']
    finally:s.close()
