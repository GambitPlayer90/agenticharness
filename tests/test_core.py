from __future__ import annotations
import asyncio
import json
import random
from pathlib import Path
import pytest
from aarsa.config import Config, ProviderConfig, RSAConfig, BudgetConfig, with_mode
from aarsa.engine import Engine,new_session,open_session
from aarsa.schema import Candidate,Action,Hypothesis
from aarsa.providers import Completion,DemoProvider
from aarsa.population import select_parents, adapt
from aarsa.budget import Budget,BudgetExhausted,token_estimate
from aarsa.context import compile_prompt
from aarsa.session import branch_session,inspect,export_session,SessionController
from aarsa.workspace import Workspace,WorkspaceError
from aarsa.tools import ToolRunner
from aarsa.store import digest, Store

@pytest.fixture
def setup(tmp_path):
    root=tmp_path/'project'; root.mkdir(); (root/'code.py').write_text('VALUE = 2\n'); (root/'.env').write_text('SECRET=should-not-leak\n'); home=tmp_path/'sessions'
    cfg=Config(provider=ProviderConfig(kind='demo',model='fixture'),rsa=RSAConfig(population=4,parents=2,generations=3,min_generations=2,blind=1,max_population=6,adaptive=False),budget=BudgetConfig(calls=100,tokens=1_000_000,seconds=30,output_tokens=1024)); cfg.verify.finalists=1
    return root,home,cfg

def test_invalid_population():
    with pytest.raises(ValueError): RSAConfig(population=2,parents=3)
    with pytest.raises(ValueError): RSAConfig(population=2,parents=2,blind=2)

def test_configuration_modes(setup):
    _,_,c=setup
    d=with_mode(c,'direct'); assert d.rsa.population==d.rsa.generations==1 and not d.scouts
    a=with_mode(d,'adaptive'); assert a.rsa.population==8 and a.scouts and a.interventions
    b=with_mode(c,'rsa'); assert not b.rsa.diversity and b.rsa.blind==0 and not b.rsa.archive

def test_no_plain_remote_credentials():
    with pytest.raises(ValueError): ProviderConfig(base_url='http://remote.example/v1')
    with pytest.raises(ValueError): ProviderConfig(base_url='https://key:secret@example.com/v1')
    with pytest.raises(ValueError): ProviderConfig(kind='local_prefix')

def test_uniform_and_diverse_parents():
    pop=[Candidate(id=str(i),generation=1,slot=i,parents=[],blind=False,answer=f'idea {i}') for i in range(8)]
    for diverse in (False,True):
        for i in range(30):
            selected=select_parents(pop,3,random.Random(i),diverse)
            assert len({c.id for c in selected})==3
    assert len({tuple(c.id for c in select_parents(pop,3,random.Random(i),True)) for i in range(20)})>10

def test_adaptive_decisions():
    cfg=RSAConfig(population=4,parents=2,blind=1,max_population=8)
    assert adapt(cfg,4,1,0,5,True,False)==(5,None)
    assert adapt(cfg,5,3,2,0,False,False)==(5,'stagnation')
    assert adapt(cfg,4,2,0,5,False,True)==(4,'decisive_oracle')
    assert adapt(cfg,4,6,0,5,True,False)==(4,'generation_limit')

def test_artifact_integrity(setup):
    root,home,cfg=setup; s=new_session(home,'inspect',cfg,root)
    try:
        h=s.put(b'raw'); assert s.get(h)==b'raw'; (s.artifacts/h).write_bytes(b'corrupt')
        with pytest.raises(RuntimeError): s.get(h)
        with pytest.raises(ValueError): s.get('../../etc/passwd')
    finally: s.close()

def test_snapshot_and_patch_conflict(setup,tmp_path):
    root,home,cfg=setup; s=new_session(home,'edit',cfg,root); w=Workspace(s,cfg.tools)
    try:
        clone=tmp_path/'clone'; w.checkout(clone); assert not (clone/'.env').exists(); assert (clone/'code.py').read_text()=='VALUE = 2\n'
        (clone/'code.py').write_text('VALUE = 3\n'); (clone/'new.py').write_text('new\n'); h=w.changes(clone); assert 'VALUE = 3' in w.diff(h)
        replay=tmp_path/'replay'; w.checkout(replay); w.apply(replay,h); assert (replay/'new.py').read_text()=='new\n'
        assert (root/'code.py').read_text()=='VALUE = 2\n'; (root/'code.py').write_text('conflict\n')
        with pytest.raises(WorkspaceError): w.apply(root,h)
        assert not (root/'new.py').exists()
    finally: s.close()

@pytest.mark.asyncio
async def test_tools_and_access_control(setup,tmp_path):
    root,home,cfg=setup; s=new_session(home,'inspect',cfg,root); w=Workspace(s,cfg.tools); clone=tmp_path/'clone'; w.checkout(clone); budget=Budget(s,cfg.budget)
    try:
        r=ToolRunner(s,w,clone,'one',budget); r2=ToolRunner(s,w,clone,'two',budget)
        a=await r.action(Action(name='read',args={'path':'code.py','start':1,'end':1})); assert s.get(a['artifact'])==b'VALUE = 2\n'
        assert s.get(a['meta']['file_sha'])==b'VALUE = 2\n'
        assert 'error' in await r2.action(Action(name='artifact',args={'id':a['id']}))
        assert 'error' in await r.action(Action(name='read',args={'path':'../outside'}))
        assert 'error' in await r.action(Action(name='read',args={'path':'.env'}))
        (clone/'link').symlink_to('/etc/passwd'); assert 'error' in await r.action(Action(name='read',args={'path':'link'}))
        assert 'error' in await r.action(Action(name='run',args={'argv':['echo','hi']}))
        assert 'id' in await r.action(Action(name='write',args={'path':'code.py','content':'changed\n'}))
        assert s.get(a['artifact'])==b'VALUE = 2\n'
    finally:s.close()

def test_budget_reservation(setup):
    root,home,cfg=setup; s=new_session(home,'budget',cfg,root)
    try:
        b=Budget(s,BudgetConfig(calls=1,tokens=500,seconds=30,output_tokens=256)); p=cfg.provider
        id=b.reserve('test','abc',256,p); assert s.usage()['calls']==1
        with pytest.raises(BudgetExhausted): b.reserve('other','a',256,p)
        b.settle(id,p,10,20); assert s.usage()['tokens']==30 and s.usage()['estimated_calls']==0
        assert not b.can_call()
    finally:s.close()

def test_context_compacts_but_preserves_refs():
    base={'task':'Keep original task','parents':[{'id':'A','packet_evidence':'E-a','answer':'x'*20000,'hypotheses':[]}],'role':'worker'}
    obs=[{'id':'E-b','preview':'y'*20000,'kind':'source'}]; prompt,window=compile_prompt(base,obs,4096,8192)
    data=json.loads(prompt); assert data['task']==base['task']; assert data['parents'][0]['packet_evidence']=='E-a'; assert data['observations'][0]['id']=='E-b'; assert window<=8192

class RecordingProvider(DemoProvider):
    def __init__(self,config,seen): super().__init__(config); self.seen=seen
    async def complete(self,system,prompt,max_tokens,timeout):
        self.seen.append(json.loads(prompt)); return await super().complete(system,prompt,max_tokens,timeout)

@pytest.mark.asyncio
async def test_full_rsa_and_blind_injection(setup):
    root,home,cfg=setup; seen=[]; s=new_session(home,'investigate',cfg,root)
    try:
        result=await Engine(s,lambda p,r:RecordingProvider(p,seen)).run()
        assert result.generations==3 and result.selected
        cs=s.candidates(); assert len(cs)==12 and all(c.status=='complete' for c in cs)
        for c in cs:
            if c.generation==1: assert not c.parents
            elif c.blind: assert not c.parents
            else: assert len(set(c.parents))==2 and all(s.candidate(id).generation==c.generation-1 for id in c.parents)
        injected=[p for p in seen if p['role']=='worker' and p['generation']>1]
        assert injected
        for p in injected:
            if p['blind']: assert p['parents']==p['archive']==[]
            else: assert len(p['parents'])==2 and all('packet_evidence' in x for x in p['parents'])
        assert any(e['kind']=='generation.committed' for e in s.events(limit=10000))
        assert result.usage['calls']==len(seen)
        assert not (root/'new.py').exists()
    finally:s.close()

@pytest.mark.asyncio
async def test_hard_call_limit(setup):
    root,home,cfg=setup; cfg.budget.calls=3; s=new_session(home,'inspect',cfg,root)
    try:
        result=await Engine(s).run(); assert result.usage['calls']<=3 and result.stop_reason=='budget_exhausted'
    finally:s.close()

@pytest.mark.asyncio
async def test_stagnation_early_stop(setup):
    root,home,cfg=setup; cfg.rsa.generations=6; cfg.rsa.adaptive=True; s=new_session(home,'inspect',cfg,root)
    try:
        r=await Engine(s).run(); assert r.stop_reason=='stagnation' and r.generations<6
    finally:s.close()

@pytest.mark.asyncio
async def test_cancel_resume_and_lock(setup):
    root,home,cfg=setup; started=asyncio.Event(); s=new_session(home,'inspect',cfg,root)
    class Slow(DemoProvider):
        async def complete(self,*args): started.set(); await asyncio.sleep(30); return await super().complete(*args)
    task=asyncio.create_task(Engine(s,lambda p,r:Slow(p)).run())
    try:
        await asyncio.wait_for(started.wait(),3); other=open_session(home,s.path.name)
        try:
            with pytest.raises(RuntimeError,match='already running'): await Engine(other).run()
        finally:other.close()
        task.cancel()
        with pytest.raises(asyncio.CancelledError): await task
        assert s.info()['status']=='interrupted'; assert s.info()['checkpoint']['generation']==0; assert s.usage()['calls']>0
        assert not list(s.path.glob('g*-w*-*'))
        result=await Engine(s).run(); assert result.selected and result.generations==3
    finally:s.close()

@pytest.mark.asyncio
async def test_branch_keeps_baseline_and_lineage(setup,tmp_path):
    root,home,cfg=setup; s=new_session(home,'inspect',cfg,root)
    try:
        r=await Engine(s).run(); old={c.id for c in s.candidates()}; (root/'code.py').write_text('external drift\n')
        child=branch_session(home,s,'try another approach')
        try:
            assert child.meta('branch_origin')['session']==s.path.name
            assert child.meta('baseline')['code.py']['sha']==digest(b'VALUE = 2\n')
            cr=await Engine(child).run(); assert cr.selected
            assert any(set(c.parents)&old for c in child.candidates() if c.generation==1)
        finally:child.close()
        export=export_session(s,tmp_path/'export.zip'); import zipfile
        with zipfile.ZipFile(export) as z: assert z.testzip() is None and 'session.sqlite' in z.namelist()
    finally:s.close()

@pytest.mark.asyncio
async def test_forged_evidence_downgraded(setup):
    root,home,cfg=setup; cfg=with_mode(cfg,'direct'); s=new_session(home,'test',cfg,root)
    class Forged(DemoProvider):
        async def complete(self,system,prompt,max_tokens,timeout):
            if json.loads(prompt)['role']=='review':return await super().complete(system,prompt,max_tokens,timeout)
            return Completion(json.dumps({'answer':'claim','hypotheses':[{'claim':'forged','status':'supported','evidence':['E-invented']}],'done':True}),10,20)
    try:
        result=await Engine(s,lambda p,r:Forged(p)).run(); h=s.candidate(result.selected).hypotheses[0]; assert h.status=='open' and h.evidence==[]
    finally:s.close()

@pytest.mark.asyncio
async def test_scout_and_intervention_calls_counted(setup):
    root,home,cfg=setup; cfg.rsa=RSAConfig(population=2,parents=1,generations=1,min_generations=1,blind=0,max_population=2,adaptive=False); seen=[]; s=new_session(home,'test',cfg,root)
    class Scout(DemoProvider):
        async def complete(self,system,prompt,max_tokens,timeout):
            obj=json.loads(prompt);seen.append(obj)
            if obj['role']!='worker':return await super().complete(system,prompt,max_tokens,timeout)
            if not obj['observations']: return Completion(json.dumps({'actions':[{'name':'scout','args':{'query':'VALUE','difficulty':2}}]}),10,10)
            return Completion(json.dumps({'answer':'partial','open_questions':['unknown'], 'done':True}),10,10)
    try:
        r=await Engine(s,lambda p,r:Scout(p)).run(); assert r.selected
        events=s.events(limit=10000); assert sum(e['kind']=='scout.routed' for e in events)==2; assert sum(e['kind']=='intervention.triggered' for e in events)==2
        assert sum(x['role']=='scout' for x in seen)==12; assert r.usage['calls']==len(seen)
    finally:s.close()

@pytest.mark.asyncio
async def test_clean_patch_and_executable_oracle(setup):
    root,home,cfg=setup; cfg=with_mode(cfg,'direct'); cfg.tools.execution='trusted'; cfg.tools.allowed_commands=['python3']; cfg.verify.checks=[['python3','-c','import code as c; assert c.VALUE == 7']]
    s=new_session(home,'change value',cfg,root)
    class Edit(DemoProvider):
        async def complete(self,system,prompt,max_tokens,timeout):
            obj=json.loads(prompt)
            if obj['role']!='worker':return await super().complete(system,prompt,max_tokens,timeout)
            if not obj['observations']: return Completion(json.dumps({'actions':[{'name':'write','args':{'path':'code.py','content':'VALUE = 7\n'}}]}),10,10)
            return Completion(json.dumps({'answer':'changed','done':True}),10,10)
    try:
        r=await Engine(s,lambda p,r:Edit(p)).run(); assert r.reviews[0].oracle_pass, r.reviews[0]
        assert r.reviews[0].replay_ok and r.reviews[0].integrity_ok; assert (root/'code.py').read_text()=='VALUE = 2\n'
        assert s.candidate(r.selected).changes
    finally:s.close()
