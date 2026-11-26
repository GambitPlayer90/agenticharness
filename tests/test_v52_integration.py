"""Regression cases for the V5.1 integration audit. No live services or targets."""
import asyncio
import json
import time
from pathlib import Path
import httpx
import pytest
from aarsa.config import Config, ProviderConfig, BudgetConfig, with_mode
from aarsa.engine import Engine, new_session
from aarsa.providers import Completion, HTTPProvider
from aarsa.routing import unified_config, primary_stage_config
from aarsa.schema import Action
from aarsa.unified import ToolHub, handoff, run_unified, execute_batch
from aarsa.budget import Budget
from aarsa.runtime import ThreadedSessionController
from aarsa.diagnostics import probe_tools
from aarsa.capabilities import CapabilityRegistry

@pytest.fixture
def project(tmp_path):
    root=tmp_path/'project';root.mkdir();(root/'README.md').write_text('Original\n')
    (root/'Example.sol').write_text('contract Example {}\n')
    cfg=Config(provider=ProviderConfig(model='v52-fixture',base_url='https://v52-fixture.invalid/v1',streaming=False),budget=BudgetConfig(calls=180,tokens=2000000,seconds=1800,output_tokens=1024,concurrency=4))
    cfg.interactive.min_request_interval=0
    return root,tmp_path/'state',cfg

class Fixture:
    def __init__(self,p,fn):self.config=p;self.fn=fn
    async def complete(self,system,prompt,max_tokens,timeout):
        value=self.fn(system,json.loads(prompt));return Completion(value if isinstance(value,str) else json.dumps(value),100,30)
    async def close(self):pass

def tool(name,**args):return {'actions':[{'name':name,'args':args}],'answer':'','done':False}

def factory(fn):return lambda p,_:Fixture(p,fn)

@pytest.mark.parametrize('mode,width,calls,concurrency',[('adaptive',1,40,2),('deep',8,180,4),('extreme',16,180,4),('balanced',3,180,4)])
@pytest.mark.asyncio
async def test_atomic_handoff_respects_authorized_envelope(project,mode,width,calls,concurrency):
    root,home,cfg=project;cfg=with_mode(cfg,mode)
    s=new_session(home,'Please perform a comprehensive local review.',unified_config(cfg),root,execution='unified')
    try:
        async def phase():
            return await run_unified(s,cfg,factory(lambda _,p:tool('research',reason='Independent approaches may help',cartridge='coding')))
        assert await phase() is None
        info=s.info();actual=Config.model_validate(info['config']);assert s.meta('execution')=='investigation'
        assert info['checkpoint']['width']==width
        assert (actual.budget.calls,actual.budget.concurrency)==(calls,concurrency)
        assert actual.budget.tokens==(400000 if mode=='adaptive' else 2000000)
        assert actual.budget.seconds==(600 if mode=='adaptive' else 1800)
        assert s.usage()['calls']==1
    finally:s.close()

@pytest.mark.asyncio
async def test_research_is_available_without_classifier_gate(project):
    root,home,cfg=project;s=new_session(home,'Go ahead',cfg,root,execution='unified')
    try:
        hub=ToolHub(s,cfg,Budget(s,cfg.budget));assert 'research' in hub.specs
        direct=with_mode(cfg,'direct');assert 'research' not in ToolHub(s,direct,Budget(s,direct.budget)).specs
    finally:s.close()

@pytest.mark.asyncio
async def test_security_guidance_and_primary_completion(project):
    root,home,cfg=project;s=new_session(home,'Audit this repo for vulnerabilities',cfg,root,execution='unified')
    try:
        def fn(system,p):
            from aarsa.cartridges import BUILTINS
            assert BUILTINS['security'].guidance in system
            assert 'research_record' in {x['name'] for x in p['tools']}
            return 'No problems found.'
        result=await Engine(s,factory(fn)).run()
        assert result.stop_reason=='audit_incomplete' and s.info()['status']=='blocked'
        assert s.meta('baseline') is None and result.usage['calls']==1
        assert 'no complete independent audit' in result.answer
    finally:s.close()

@pytest.mark.asyncio
async def test_security_handoff_keeps_scope_and_mode(project):
    root,home,cfg=project;cfg.security.review_scope=['Example.sol'];cfg=with_mode(cfg,'deep')
    s=new_session(home,'Audit this repo for vulnerabilities',cfg,root,execution='unified')
    try:
        assert await run_unified(s,cfg,factory(lambda _,p:tool('research',reason='authorized review'))) is None
        assert s.info()['config']['cartridge']=='security'
        assert s.info()['config']['security']['full_review'] is True
        assert s.meta('audit_scope')['paths']==['Example.sol']
        assert s.info()['checkpoint']['width']==8
    finally:s.close()

@pytest.mark.asyncio
async def test_retry_reconciles_explicit_url(project,monkeypatch):
    from aarsa.web_fetch import FetchError
    root,home,cfg=project;url='https://docs.example/guide';attempts=[]
    def download(u,limit,timeout):
        attempts.append(u)
        if len(attempts)==1:raise FetchError('temporary fixture error')
        return b'Fixture text successfully retrieved.',{'requested_url':u,'url':u,'content_type':'text/plain','retrieved_at':time.time(),'http_status':200,'redirects':[]}
    monkeypatch.setattr('aarsa.web_fetch.download',download)
    s=new_session(home,'Read '+url,cfg,root,execution='unified')
    try:
        def fn(_,p):return tool('web_fetch',url=url,refresh=True) if len(p['observations'])==1 else 'Read the recovered document.'
        result=await Engine(s,factory(fn)).run();assert result.stop_reason=='conversation_complete'
        assert result.diagnostics['tool_failures'] and not result.diagnostics['unresolved_tool_failures']
        assert s.info()['status']=='complete' and len(attempts)==2
    finally:s.close()

@pytest.mark.asyncio
async def test_search_failure_is_blocked(project):
    root,home,cfg=project;s=new_session(home,'Search the web for public documentation',cfg,root,execution='unified')
    try:
        result=await Engine(s,factory(lambda _,p:tool('web_search',query='public documentation') if not p['observations'] else 'Search is not configured.')).run()
        assert result.stop_reason=='conversation_partial' and s.info()['status']=='blocked'
        assert result.diagnostics['unresolved_tool_failures']
    finally:s.close()

@pytest.mark.asyncio
async def test_primary_continue_retains_usage_and_workspace(project):
    root,home,cfg=project;cfg.interactive.agent_turns=1
    def fn(_,p):
        if not p['observations']:return tool('write',path='notes.txt',content='local draft')
        if len(p['observations'])==1:return tool('read',path='notes.txt')
        assert 'local draft' in p['observations'][-1]['preview'];return 'Completed the draft.'
    c=ThreadedSessionController(home,root,cfg,engine_factory=lambda s:Engine(s,factory(fn)))
    try:
        first=await c.start('Create notes',execution='unified',run_config=unified_config(cfg))
        assert first.stop_reason=='primary_turn_limit' and c.store.info()['status']=='paused'
        assert first.usage['calls']==1
        sid=first.session
        second=await (await c.continue_run(sid,4,100000,30))
        assert second.session==sid and second.stop_reason=='conversation_complete' and second.usage['calls']==3
        assert len([e for e in c.store.events(limit=10000) if e['kind']=='workspace.snapshot'])==1
        assert not (root/'notes.txt').exists()
    finally:await c.stop();c.close()

@pytest.mark.asyncio
async def test_working_state_continuity_and_conflict(project):
    root,home,cfg=project;s=new_session(home,'Edit README',cfg,root,execution='unified')
    try:
        result=await Engine(s,factory(lambda _,p:tool('edit',path='README.md',old='Original',new='Draft') if not p['observations'] else 'Edited.')).run()
        sid=result.session;assert result.selected=='primary'
    finally:s.close()
    history=[{'role':'user','content':'Edit README'},{'role':'assistant','content':'Edited.','session':sid}]
    t=new_session(home,'Read the file you just edited',cfg,root,history,execution='unified')
    try:
        def fn(_,p):
            if not p['observations']:return tool('read',path='README.md')
            assert 'Draft' in p['observations'][-1]['preview'];return 'Draft retained.'
        result=await Engine(t,factory(fn)).run();assert result.stop_reason=='conversation_complete'
        assert t.meta('working_origin')==sid and (root/'README.md').read_text()=='Original\n'
    finally:t.close()
    (root/'README.md').write_text('Conflicting user change\n')
    t=new_session(home,'Read the edited file',cfg,root,history,execution='unified')
    try:
        hub=ToolHub(t,cfg,Budget(t,cfg.budget));r=await hub.action(Action(name='read',args={'path':'README.md'}))
        assert 'conflict' in r['error'] and not (t.path/'primary-checkout').exists()
        assert (root/'README.md').read_text()=='Conflicting user change\n'
    finally:t.close()

@pytest.mark.asyncio
async def test_working_state_does_not_cross_projects_or_permissions(project):
    root,home,cfg=project;s=new_session(home,'Create draft',cfg,root,execution='unified')
    try:
        result=await Engine(s,factory(lambda _,p:tool('write',path='notes.txt',content='local draft') if not p['observations'] else 'Draft.')).run();sid=result.session
    finally:s.close()
    history=[{'role':'assistant','content':'Draft.','session':sid}]
    other=root.parent/'other';other.mkdir();(other/'README.md').write_text('Other')
    for target,policy in [(other,cfg),(root,cfg.model_copy(deep=True))]:
        if target==root:policy.tools.allow_edits=False
        t=new_session(home,'Read earlier notes',policy,target,history,execution='unified')
        try:
            h=ToolHub(t,policy,Budget(t,policy.budget));r=await h.action(Action(name='read',args={'path':'notes.txt'}));assert r.get('error') and t.meta('working_origin') is None
        finally:t.close()

@pytest.mark.asyncio
async def test_parallel_public_reads_ordered_results_and_durable_batch(project,monkeypatch):
    root,home,cfg=project;s=new_session(home,'Read docs',cfg,root,execution='unified');hub=ToolHub(s,cfg,Budget(s,cfg.budget));active=0;peak=0
    async def fake(a):
        nonlocal active,peak
        active+=1;peak=max(peak,active)
        await asyncio.sleep(.04 if a.args['url'].endswith('/a') else .01)
        active-=1;return {'source':a.args['url']}
    monkeypatch.setattr(hub,'action',fake)
    rows=[];actions=[Action(name='web_fetch',args={'url':'https://docs.example/'+x}) for x in ('a','b','c')]
    try:
        results=await execute_batch(hub,actions,rows)
        assert peak==3 and [x['source'] for x in results]==[a.args['url'] for a in actions]
        assert len(s.meta('primary_observations'))==3 and s.meta('primary_pending') is None
    finally:s.close()

@pytest.mark.asyncio
async def test_dependent_writes_are_serialized(project):
    root,home,cfg=project;s=new_session(home,'Edit then read',cfg,root,execution='unified');hub=ToolHub(s,cfg,Budget(s,cfg.budget))
    try:
        result=await execute_batch(hub,[Action(name='write',args={'path':'notes.txt','content':'new draft'}),Action(name='read',args={'path':'notes.txt'})],[])
        assert 'new draft' in result[1]['preview']
    finally:s.close()

@pytest.mark.asyncio
async def test_native_malformed_falls_back_without_running_call(project):
    root,home,cfg=project;cfg.provider.base_url='https://v52-malformed.invalid/v1';seen=[]
    def handler(req):
        body=json.loads(req.content);seen.append(body)
        if 'tools' in body:msg={'content':'','tool_calls':[{'id':'bad','type':'function','function':{'name':'write','arguments':'{"path":"bad.txt"'}}]};finish='tool_calls'
        else:msg={'content':'Compatibility fallback works.'};finish='stop'
        return httpx.Response(200,json={'choices':[{'message':msg,'finish_reason':finish}],'usage':{'prompt_tokens':100,'completion_tokens':20}})
    class Gateway(HTTPProvider):
        def __init__(self,p):self.config=p;self.client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    s=new_session(home,'Hello',cfg,root,execution='unified')
    try:
        result=await Engine(s,lambda p,_:Gateway(p)).run();assert result.stop_reason=='conversation_complete' and len(seen)==2
        assert not s.meta('baseline') and not (root/'bad.txt').exists()
    finally:s.close()

@pytest.mark.asyncio
async def test_explicit_provider_probe_persists_capability(project):
    root,home,cfg=project
    def handler(req):
        return httpx.Response(200,json={'choices':[{'message':{'content':None,'tool_calls':[{'id':'probe','type':'function','function':{'name':'diagnostic_echo','arguments':'{"value":"ping"}'}}]},'finish_reason':'tool_calls'}],'usage':{'prompt_tokens':100,'completion_tokens':20}})
    class Gateway(HTTPProvider):
        def __init__(self,p):self.config=p;self.client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    home.mkdir();answer=await probe_tools(cfg.provider,home,factory=Gateway)
    assert 'valid function call' in answer and CapabilityRegistry(home).read(cfg.provider)['native_tools_supported'] is True

def test_oversized_observation_keeps_retrievable_pointer():
    from aarsa.unified import compact_observations
    rows=[{'id':'E-1','artifact':'a'*64,'source':'x'*10000,'preview':'y'*10000,'kind':'source'}]
    packet=json.loads(compact_observations(rows,512,len,lambda obs:json.dumps({'observations':obs,'task':'read'})))
    assert packet['observations'][0]['id']=='E-1'
    assert packet['observations'][0]['artifact']=='a'*64
    assert rows[0]['preview']=='y'*10000
