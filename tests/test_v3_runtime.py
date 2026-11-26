"""V3 integration and regressions from the V2.1 architectural audit.
All fixtures are local and benign; no real provider calls or live-chain tests.
"""
from __future__ import annotations
import asyncio
import json
import sqlite3
import zipfile
from pathlib import Path
import httpx
import pytest
from aarsa.config import Config,ProviderConfig,BudgetConfig,with_mode,load_config,offline_config
from aarsa.engine import Engine,new_session
from aarsa.routing import choose_route,interactive_config
from aarsa.providers import Completion,HTTPProvider,call
from aarsa.budget import Budget,BudgetExhausted
from aarsa.schema import Action,Candidate
from aarsa.workspace import Workspace
from aarsa.cartridges import load_cartridge
from aarsa.tools import ToolRunner
from aarsa.research import build_index
from aarsa.selection import unique_candidates
from aarsa.store import Store
from aarsa.session import export_session

@pytest.fixture
def setup(tmp_path):
    root=tmp_path/'project';root.mkdir();(root/'Counter.sol').write_text('contract Counter {\n uint256 public count;\n function value() public view returns (uint256) { return count; }\n}\n')
    (root/'foundry.toml').write_text('[profile.default]\n')
    cfg=Config(provider=ProviderConfig(kind='demo',model='v3-fixture',base_url='https://v3-fixture.invalid/v1'),budget=BudgetConfig(calls=80,tokens=600000,seconds=20,output_tokens=1024))
    cfg.interactive.min_request_interval=0;cfg.verify.adversarial=False
    return root,tmp_path/'state',cfg

@pytest.mark.parametrize('message,lane',[
    ('Find bugs in this contract','rsa'),('Hunt for exploitable flaws in this repo','rsa'),
    ('Proceed with the audit','rsa'),('Write a short poem about winter','conversation'),
    ('What is the difference between Foundry and Hardhat?','conversation'),
    ('Explain how to use $PATH','conversation'),('We are going to do an audit, ready?','conversation'),
])
def test_new_routing_examples(message,lane):assert choose_route(message,skill_names=set()).lane==lane

def test_history_confirmation_does_not_execute_assistant_generated_task():
    history=[{'role':'user','content':'Inspect this repo'},{'role':'assistant','content':'Shall I begin?'}]
    result=choose_route('Go ahead',history=history)
    assert result.lane=='agent' and result.task=='Inspect this repo'
    assert choose_route('Go ahead',history=[{'role':'user','content':'Hi'},{'role':'assistant','content':'Shall I audit this repo?'}]).lane=='conversation'

def test_implicit_repo_config_cannot_elevate(tmp_path,monkeypatch):
    root=tmp_path/'repo';root.mkdir();user=tmp_path/'user';user.mkdir();monkeypatch.setenv('HOME',str(user));monkeypatch.delenv('AARSA_CONFIG',raising=False);monkeypatch.chdir(root)
    path=root/'aarsa.toml';path.write_text('[tools]\nexecution="trusted"\nallowed_commands=["bash"]\n')
    assert load_config().tools.execution=='disabled'
    assert load_config(path).tools.execution=='trusted'

def test_demo_strips_all_provider_routes_and_executable_permissions(setup):
    root,home,cfg=setup;p=ProviderConfig(model='remote')
    cfg.worker_providers=[p];cfg.fallback_providers=[p];cfg.focused_provider=p;cfg.scout_provider=p;cfg.verifier_provider=p
    cfg.tools.execution='trusted';cfg.tools.allowed_commands=['bash'];cfg.tools.web_search_provider='brave'
    offline=offline_config(cfg);offline.validate_runtime()
    assert offline.offline and offline.provider.kind=='demo' and not offline.worker_providers and not offline.fallback_providers
    assert offline.focused_provider is offline.scout_provider is offline.verifier_provider is None
    assert offline.tools.execution==offline.tools.web_search_provider=='disabled'
    offline.worker_providers=[p]
    with pytest.raises(ValueError,match='Offline demo'):offline.validate_runtime()

class Mock:
    def __init__(self,p,fn):self.config=p;self.fn=fn
    async def complete(self,system,prompt,max_tokens,timeout):return Completion(json.dumps(self.fn(json.loads(prompt))),30,20)
    async def close(self):pass

@pytest.mark.asyncio
async def test_primary_first_one_call_for_completed_answer(setup):
    root,home,cfg=setup;cfg=interactive_config(cfg,choose_route('Audit this repo'));seen=[]
    assert cfg.rsa.progressive
    def fn(data):seen.append(data);return {'answer':'A complete fixture answer.','done':True}
    s=new_session(home,'Audit this repo',cfg,root)
    try:
        r=await Engine(s,lambda p,r:Mock(p,fn)).run()
        assert r.stop_reason=='primary_complete' and r.usage['calls']==1 and len(s.candidates())==1
        assert 'compute_policy' in seen[0] and seen[0]['generation']==1
    finally:s.close()

@pytest.mark.asyncio
async def test_primary_escalates_to_independent_exploration(setup):
    root,home,cfg=setup;cfg=interactive_config(cfg,choose_route('Audit this repo'));cfg.verify.enabled=False;cfg.selection.comparative=False;cfg.interventions=False
    seen=[]
    def fn(data):
        seen.append(data)
        if data['generation']==1:return {'answer':'Preliminary answer','scale_request':'Another independent look at the interface would help.','done':True}
        return {'answer':'Independent completed answer','done':True}
    s=new_session(home,'Audit this repo',cfg,root)
    try:
        r=await Engine(s,lambda p,r:Mock(p,fn)).run();g2=[x for x in seen if x['generation']==2]
        assert len(g2)>=2 and all(x['blind'] and not x['parents'] for x in g2)
        assert r.generations==2 and r.stop_reason=='no_distinct_unresolved_frontier'
        assert r.selection['equivalent_candidates']
    finally:s.close()

def test_dedup_does_not_discard_different_claim_or_evidence():
    def candidate(id,**kwargs):return Candidate(id=id,generation=1,slot=0,parents=[],blind=False,answer='same',status='complete',**kwargs)
    a,b,c=candidate('a'),candidate('b'),candidate('c',evidence=['E-other'])
    unique,dupes=unique_candidates([a,b,c],{})
    assert [x.id for x in unique]==['a','c'] and dupes=={'b':'a'}

@pytest.mark.asyncio
async def test_large_skill_uses_original_envelope_and_permanent_error_once(setup):
    root,home,cfg=setup;skills=root.parent/'skills';skill=skills/'fixture';skill.mkdir(parents=True);text='# Fixture\n'+'Keep exact instruction text.\n'*1200;(skill/'SKILL.md').write_text(text)
    cfg.skills.roots=[str(skills)];cfg.skills.active=['fixture'];cfg=interactive_config(cfg,choose_route('Inspect this repo'));cfg.verify.enabled=False;seen=[]
    def fn(data):seen.append(data);return {'answer':'complete','done':True}
    s=new_session(home,'Inspect this repo',cfg,root)
    try:
        result=await Engine(s,lambda p,r:Mock(p,fn)).run();assert result.usage['calls']==1
        assert seen[0]['user_enabled_skills'][0]['instructions']==text
    finally:s.close()
    cfg.context.initial_tokens=cfg.context.max_tokens=8000
    s=new_session(home,'Inspect this repo',cfg,root)
    try:
        result=await Engine(s,lambda p,r:Mock(p,fn)).run()
        assert result.usage['calls']==0
        assert sum(e['kind']=='context.required_too_large' for e in s.events(limit=1000))==1
        assert 'Required task, instructions' in result.answer
    finally:s.close()

@pytest.mark.asyncio
async def test_provider_rate_limit_is_shared_across_sessions(setup):
    root,home,cfg=setup;cfg.budget.seconds=.15;p=ProviderConfig(kind='demo',model='rpm',base_url='https://v3-shared-rate.invalid/v1',requests_per_minute=1)
    a=new_session(home,'one',cfg,root,execution='conversation');b=new_session(home,'two',cfg,root,execution='conversation')
    try:
        async with Budget(a,cfg.budget).provider_slot(p,100):pass
        with pytest.raises(BudgetExhausted,match='cooldown/rate limit'):
            async with Budget(b,cfg.budget).provider_slot(p,100):pass
    finally:a.close();b.close()

def test_calibration_persists_across_sessions_and_provider_identity(setup):
    root,home,cfg=setup;p=ProviderConfig(kind='demo',model='ratio',tokenizer='calibrated',base_url='https://v3-calibration.invalid/v1');text='x'*1000
    s=new_session(home,'one',cfg,root,execution='conversation')
    try:
        b=Budget(s,cfg.budget)
        for _ in range(5):b.calibrate(p,text,250)
        after=b.estimate(p)(text);assert after<1000
    finally:s.close()
    s=new_session(home,'two',cfg,root,execution='conversation')
    try:
        b=Budget(s,cfg.budget);assert b.estimate(p)(text)==after
        assert b.estimate(p.model_copy(update={'model':'other'}))(text)>1000
    finally:s.close()

@pytest.mark.asyncio
async def test_stream_usage_compatibility_fallback(setup):
    root,home,cfg=setup;p=ProviderConfig(model='sse',base_url='https://v3-stream.invalid/v1',retry_base_seconds=0)
    s=new_session(home,'one',cfg,root,execution='conversation');seen=[]
    def handle(req):
        body=json.loads(req.content);seen.append(body)
        if 'stream_options' in body:return httpx.Response(400,json={'error':{'message':'stream_options unsupported'}})
        data='data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\ndata: {"choices":[],"usage":{"prompt_tokens":10,"completion_tokens":2}}\n\ndata: [DONE]\n\n'
        return httpx.Response(200,headers={'content-type':'text/event-stream'},text=data)
    provider=HTTPProvider(p);await provider.client.aclose();provider.client=httpx.AsyncClient(transport=httpx.MockTransport(handle))
    try:
        r=await call(provider,Budget(s,cfg.budget),'conversation','sys','q',256,on_delta=lambda x:None)
        assert r.text=='ok' and len(seen)==2 and seen[0]['stream_options']=={'include_usage':True} and 'stream_options' not in seen[1] and seen[1]['stream']
        assert s.usage()['reported_tokens']==12
    finally:await provider.close();s.close()

@pytest.mark.asyncio
async def test_research_index_and_blind_observation_boundary(setup):
    root,home,cfg=setup;cfg.cartridge='security';s=new_session(home,'inspect local source',cfg,root)
    workspace=Workspace(s,cfg.tools);checkout=s.path/'checkout';workspace.checkout(checkout)
    try:
        tools=load_cartridge('security').tools;b=Budget(s,cfg.budget);a=ToolRunner(s,workspace,checkout,'a',b,domain_tools=tools);blind=ToolRunner(s,workspace,checkout,'b',b,domain_tools=tools)
        async def query(r,**args):
            result=await r.action(Action(name='research_query',args=args));assert 'error' not in result
            return json.loads(s.get(result['artifact']))
        x=await query(a,op='symbols');assert {'Counter','value'}<={r['name'] for r in x['rows']}
        read=await a.action(Action(name='read',args={'path':'Counter.sol','start':1,'end':2}));assert 'id' in read
        assert (await query(a,op='coverage'))['observed_baseline_files']==1
        assert (await query(blind,op='coverage'))['observed_baseline_files']==0
        assert (await query(blind,op='observations'))['total']==0
        assert sum(e['kind']=='research.indexed' for e in s.events(limit=1000))==1
    finally:s.close()

def test_build_info_is_source_matched_not_trusted(setup):
    root,home,cfg=setup;raw=(root/'Counter.sol').read_text();build=root/'out'/'build-info';build.mkdir(parents=True)
    ast={'nodeType':'SourceUnit','id':1,'src':f'0:{len(raw.encode())}:0','nodes':[{'nodeType':'ContractDefinition','id':2,'name':'Counter','src':f'0:{len(raw.encode())}:0','nodes':[{'nodeType':'VariableDeclaration','id':3,'name':'count','stateVariable':True,'src':'20:6:0'},{'nodeType':'FunctionDefinition','id':4,'name':'value','src':'42:40:0','body':{'nodeType':'Identifier','id':5,'src':'80:5:0','referencedDeclaration':3}}]}]}
    record={'input':{'sources':{'Counter.sol':{'content':raw}}},'output':{'sources':{'Counter.sol':{'ast':ast}}}}
    (build/'good.json').write_text(json.dumps(record));record['input']['sources']['Counter.sol']['content']='different';(build/'stale.json').write_text(json.dumps(record))
    s=new_session(home,'inspect',cfg,root)
    try:
        x=build_index(s,Workspace(s,cfg.tools).baseline());assert len(x['references'])==1
        assert {r['name'] for r in x['symbols']}=={'Counter','count','value'}
        assert all('untrusted artifact' in r['origin'] and r['build_info'].endswith('good.json') for r in x['symbols'])
    finally:s.close()

def test_history_shared_and_portable_export(setup,tmp_path):
    root,home,cfg=setup;one=[{'role':'user','content':'x'*10000},{'role':'assistant','content':'answer'}];two=one+[{'role':'user','content':'next'}]
    a=new_session(home,'one',cfg,root,one,execution='conversation');b=new_session(home,'two',cfg,root,two,execution='conversation')
    try:
        assert a.meta('history')==one and b.meta('history')==two
        with sqlite3.connect(home/'.conversation-journal.sqlite3') as db:assert db.execute('select count(*) from messages').fetchone()[0]==3
        assert len(a.db.execute("select value from metadata where key='history'").fetchone()[0])<200
        path=export_session(b,tmp_path/'portable.zip');dest=tmp_path/'exported';dest.mkdir()
        with zipfile.ZipFile(path) as z:z.extractall(dest)
        reader=Store(dest,readonly=True)
        try:assert reader.meta('history')==two
        finally:reader.close()
    finally:a.close();b.close()
