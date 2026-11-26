"""End-to-end unified agent regressions. Public-document fixtures and local files only."""
from __future__ import annotations
import asyncio,json,socket,time
from pathlib import Path
import httpx
import pytest
from aarsa.config import Config,ProviderConfig,BudgetConfig,offline_config
from aarsa.engine import Engine,new_session
from aarsa.providers import Completion,HTTPProvider
from aarsa.routing import unified_config
from aarsa.unified import ToolHub,parse_turn
from aarsa.schema import Action
from aarsa.budget import Budget
from aarsa.web_fetch import public_url,resolve_public,extract,FetchError,explicit_document_urls
from aarsa.terminal import TerminalApp
from aarsa.runtime import ThreadedSessionController
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

@pytest.fixture
def setup(tmp_path):
    root=tmp_path/'project';root.mkdir();(root/'README.md').write_text('Old wording.\n');(root/'foundry.toml').write_text('[profile.default]\n')
    cfg=Config(provider=ProviderConfig(model='v51-fixture',base_url='https://v51-fixture.invalid/v1',streaming=False),budget=BudgetConfig(calls=24,tokens=1000000,seconds=30,output_tokens=1024))
    cfg.interactive.min_request_interval=0;cfg.budget.min_request_interval=0
    cfg.context.initial_tokens=16000;cfg.context.max_tokens=64000
    return root,tmp_path/'state',cfg

class Fixture:
    def __init__(self,p,fn):self.config=p;self.fn=fn
    async def complete(self,system,prompt,max_tokens,timeout):
        ans=self.fn(json.loads(prompt));return Completion(ans if isinstance(ans,str) else json.dumps(ans),120,30)
    async def close(self):pass

def turn(name,**args):return {'actions':[{'name':name,'args':args}],'done':False,'answer':''}

def docs(monkeypatch,fail=None):
    seen=[]
    def download(url,limit,timeout):
        seen.append(url)
        if fail and fail in url:raise FetchError('fixture blocked page')
        raw=(f'<html><head><title>Fixture</title></head><body><main><h1>Public documentation</h1><p>Local fixture text for {url}. This is a harmless sample document with enough text for a meaningful extraction.</p><a href="/reference">Reference</a><script>DO NOT INCLUDE SCRIPT</script></main></body></html>').encode()
        return raw,{'requested_url':url,'url':url,'redirects':[],'content_type':'text/html; charset=utf-8','http_status':200,'retrieved_at':time.time()}
    monkeypatch.setattr('aarsa.web_fetch.download',download);return seen

@pytest.mark.asyncio
async def test_planning_with_three_explicit_urls_no_workspace(setup,monkeypatch):
    root,home,cfg=setup;seen=docs(monkeypatch)
    urls=[f'https://docs.example/{x}/' for x in ('scope','information','resources')]
    task='We are going to review a local project. Before we start, please read all the contest documentation, it is very important.\n'+'\n'.join(urls)
    def fn(p):
        assert {r['source'] for r in p['observations']}==set(urls)
        assert all('Local fixture text' in r['preview'] for r in p['observations'])
        return 'I read the three fixture documents.'
    s=new_session(home,task,unified_config(cfg),root,execution='unified')
    try:
        r=await Engine(s,lambda p,_:Fixture(p,fn)).run();assert r.stop_reason=='conversation_complete',r
        assert seen==urls and r.usage['calls']==1 and r.generations==0 and s.meta('baseline') is None
        assert len(r.diagnostics['web_sources'])==3 and not s.candidates()
        for e in s.all_evidence():
            if e.kind=='web_document':assert b'<html>' in s.get(e.meta['raw_artifact']) and b'DO NOT INCLUDE SCRIPT' not in s.get(e.artifact)
    finally:s.close()

@pytest.mark.asyncio
async def test_partial_document_failure_is_not_success(setup,monkeypatch):
    root,home,cfg=setup;docs(monkeypatch,fail='blocked')
    s=new_session(home,'Please read https://docs.example/ok and https://docs.example/blocked',unified_config(cfg),root,execution='unified')
    try:
        r=await Engine(s,lambda p,_:Fixture(p,lambda _: 'One page retrieved; the other failed.')).run();assert r.stop_reason=='conversation_partial',r
        assert len(r.diagnostics['web_sources'])==1 and len(r.diagnostics['tool_failures'])==1
    finally:s.close()

@pytest.mark.asyncio
async def test_native_function_call_roundtrip(setup,monkeypatch):
    root,home,cfg=setup;seen=docs(monkeypatch);requests=[]
    def handler(req):
        body=json.loads(req.content);requests.append(body)
        assert 'web_fetch' in {t['function']['name'] for t in body['tools']}
        if len(requests)==1:
            msg={'content':'Reading the documentation.','tool_calls':[{'id':'call_fixture','type':'function','function':{'name':'web_fetch','arguments':'{"url":"https://docs.example/guide"}'}}]};finish='tool_calls'
        else:
            assert body['messages'][-1]['role']=='tool' and body['messages'][-1]['tool_call_id']=='call_fixture'
            assert 'Local fixture text' in body['messages'][-1]['content'];msg={'content':'The fixture documentation was retrieved.'};finish='stop'
        return httpx.Response(200,json={'choices':[{'message':msg,'finish_reason':finish}],'usage':{'prompt_tokens':100,'completion_tokens':20}})
    class Native(HTTPProvider):
        def __init__(self,p):self.config=p;self.client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    s=new_session(home,'Find the documentation content in the fixture.',unified_config(cfg),root,execution='unified')
    try:
        r=await Engine(s,lambda p,_:Native(p)).run();assert r.stop_reason=='conversation_complete',r
        assert seen==['https://docs.example/guide'] and r.usage['calls']==2 and not s.meta('baseline')
    finally:s.close()

@pytest.mark.asyncio
async def test_gateway_fallback_is_charged_and_model_calls_tools(setup,monkeypatch):
    root,home,cfg=setup;cfg.provider.base_url='https://v51-fallback.invalid/v1';seen=docs(monkeypatch);requests=[]
    def handler(req):
        b=json.loads(req.content);requests.append(b)
        if 'tools' in b:return httpx.Response(400,json={'error':{'message':'tools unsupported'}})
        p=json.loads(b['messages'][-1]['content']);assert 'web_fetch' in {x['name'] for x in p['tools']}
        content=json.dumps(turn('web_fetch',url='https://docs.example/fallback')) if not p['observations'] else 'Retrieved the fallback fixture.'
        return httpx.Response(200,json={'choices':[{'message':{'content':content},'finish_reason':'stop'}],'usage':{'prompt_tokens':100,'completion_tokens':20}})
    class Gateway(HTTPProvider):
        def __init__(self,p):self.config=p;self.client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    s=new_session(home,'Locate documentation content.',unified_config(cfg),root,execution='unified')
    try:
        r=await Engine(s,lambda p,_:Gateway(p)).run();assert r.stop_reason=='conversation_complete',r
        assert r.usage['calls']==3 and len(requests)==3 and len(seen)==1
        assert any(e['kind']=='provider.tool_fallback' for e in s.events())
    finally:s.close()

@pytest.mark.asyncio
async def test_lazy_read_edit_and_original_unchanged(setup):
    root,home,cfg=setup
    def fn(p):
        if not p['observations']:return turn('read',path='README.md')
        if len(p['observations'])==1:
            assert 'Old wording' in p['observations'][0]['preview'];return turn('edit',path='README.md',old='Old wording.',new='New wording.')
        return 'Updated the isolated copy.'
    s=new_session(home,'Please edit the README wording.',unified_config(cfg),root,execution='unified')
    try:
        r=await Engine(s,lambda p,_:Fixture(p,fn)).run();assert r.stop_reason=='conversation_complete',r
        assert r.selected=='primary' and s.candidate(r.selected).changes and (root/'README.md').read_text()=='Old wording.\n'
        assert (s.path/'primary-checkout'/'README.md').read_text()=='New wording.\n'
    finally:s.close()

@pytest.mark.asyncio
async def test_tool_boundaries_and_no_web(setup,monkeypatch):
    root,home,cfg=setup;cfg.tools.web_enabled=False;cfg.tools.allow_edits=False
    seen=docs(monkeypatch);s=new_session(home,'Read a document',cfg,root,execution='unified')
    try:
        h=ToolHub(s,cfg,Budget(s,cfg.budget));assert not {'web_fetch','web_search','bash','run','edit','write'}&h.specs.keys()
        for a in [Action(name='web_fetch',args={'url':'https://docs.example/'}),Action(name='read',args={'path':'../private'}),Action(name='read',args={'path':'README.md','start':True}),Action(name='write',args={'path':'README.md','content':'changed'})]:
            assert (await h.action(a)).get('error')
        assert seen==[] and (root/'README.md').read_text()=='Old wording.\n'
    finally:s.close()

@pytest.mark.asyncio
async def test_linked_document_retrieval(setup,monkeypatch):
    root,home,cfg=setup;docs(monkeypatch);s=new_session(home,'Read https://docs.example/one',cfg,root,execution='unified')
    try:
        h=ToolHub(s,cfg,Budget(s,cfg.budget));e=await h.action(Action(name='web_fetch',args={'url':'https://docs.example/one'}));assert 'error' not in e,e
        sid=s.path.name;eid=e['id']
    finally:s.close()
    history=[{'role':'assistant','content':'Read document '+eid,'session':sid}]
    t=new_session(home,'Find earlier text',cfg,root,history,execution='unified')
    try:
        h=ToolHub(t,cfg,Budget(t,cfg.budget));r=await h.action(Action(name='artifact',args={'id':eid}));assert 'Local fixture' in r['preview'] and r['meta']['origin_session']==sid
    finally:t.close()
    other=root.parent/'other';other.mkdir();t=new_session(home,'Find earlier text',cfg,other,history,execution='unified')
    try:assert (await ToolHub(t,cfg,Budget(t,cfg.budget)).action(Action(name='artifact',args={'id':eid}))).get('error')
    finally:t.close()

@pytest.mark.parametrize('url',['file:///etc/passwd','http://localhost/','https://user:pw@example.org/','https://example.org:9000/','https://example.org/\n'])
def test_public_url_validation(url):
    with pytest.raises(FetchError):public_url(url)

@pytest.mark.parametrize('address',['127.0.0.1','169.254.169.254','10.0.0.1','::1','::ffff:192.168.1.2','224.0.0.1'])
def test_public_dns_validation(monkeypatch,address):
    monkeypatch.setattr(socket,'getaddrinfo',lambda *a,**k:[(2,1,6,'',(address,80))])
    with pytest.raises(FetchError):resolve_public('example.org',80)

def test_tool_envelope_and_urls():
    with pytest.raises(ValueError):parse_turn('{"actions":[],"actions":[]}')
    assert explicit_document_urls('Do not fetch https://example.org/')==[]
    assert explicit_document_urls('Read https://example.org/#section')==['https://example.org/']
    assert parse_turn('Ordinary chat.')['answer']=='Ordinary chat.'

def test_offline_flags(setup):
    root,home,cfg=setup;cfg=offline_config(cfg)
    s=new_session(home,'Hello',cfg,root,execution='unified')
    try:assert not {'web_fetch','web_search','bash','run'}&ToolHub(s,cfg,Budget(s,cfg.budget)).specs.keys()
    finally:s.close()

@pytest.mark.asyncio
async def test_actual_tui_document_request(setup,monkeypatch):
    root,home,cfg=setup;seen=docs(monkeypatch)
    def fn(packet):
        assert packet['observations'] and 'Local fixture text' in packet['observations'][0]['preview']
        return 'I have read the fixture document.'
    c=ThreadedSessionController(home,root,cfg,lambda s:Engine(s,lambda p,_:Fixture(p,fn)))
    async def until(fn):
        async with asyncio.timeout(10):
            while not fn():await asyncio.sleep(.02)
    with create_pipe_input() as inp:
        app=TerminalApp(home,root,cfg,controller=c,input=inp,output=DummyOutput());task=asyncio.create_task(app.run_async())
        try:
            await until(lambda:app.app.is_running)
            inp.send_text('Before we start, read https://docs.example/tui\r')
            await until(lambda:not app._live and 'Session ' in app.log.text)
            assert 'I have read the fixture document.' in app.log.text and 'Retrieved documents:' in app.log.text
            assert 'https://docs.example/tui' in app.log.text and seen==['https://docs.example/tui']
            assert c.store.meta('execution')=='unified' and c.store.meta('baseline') is None
            inp.send_text('\x11');await asyncio.wait_for(task,5)
        finally:
            if not task.done():app.app.exit();await asyncio.wait_for(task,5)

@pytest.mark.asyncio
async def test_research_worker_document_fetch_respects_evidence_boundary(setup,monkeypatch):
    root,home,cfg=setup;seen=docs(monkeypatch)
    from aarsa.workspace import Workspace
    from aarsa.tools import ToolRunner
    s=new_session(home,'Local documentation review',cfg,root,execution='investigation')
    try:
        w=Workspace(s,cfg.tools);w.snapshot(root)
        first=ToolRunner(s,w,root,'a',Budget(s,cfg.budget))
        second=ToolRunner(s,w,root,'b',Budget(s,cfg.budget))
        e=await first.action(Action(name='web_fetch',args={'url':'https://docs.example/worker'}))
        assert e['kind']=='web_document' and len(seen)==1
        args={'id':e['id'],'query':'fixture text'}
        result=await first.action(Action(name='web_find',args=args))
        assert 'fixture text' in s.get(result['artifact']).decode()
        assert 'error' in await second.action(Action(name='web_find',args=args))
        cfg.tools.web_enabled=False
        assert 'error' in await first.action(Action(name='web_fetch',args={'url':'https://docs.example/disabled'}))
        assert len(seen)==1
    finally:s.close()

@pytest.mark.asyncio
async def test_native_sse_assembles_complete_arguments_and_usage(setup,monkeypatch):
    root,home,cfg=setup;seen=docs(monkeypatch);cfg.provider.streaming=True;requests=[]
    def handler(req):
        body=json.loads(req.content);requests.append(body);assert body['stream'] is True
        if len(requests)==1:
            packets=[{'choices':[{'index':0,'delta':{'content':'Reading the fixture.'},'finish_reason':None}]},
                     {'choices':[{'index':0,'delta':{'tool_calls':[{'index':0,'id':'call_1','type':'function','function':{'name':'web_fetch','arguments':'{"url":'}}]},'finish_reason':None}]},
                     {'choices':[{'index':0,'delta':{'tool_calls':[{'index':0,'function':{'arguments':'"https://docs.example/stream"}'}}]},'finish_reason':'tool_calls'}]}]
        else:
            assert body['messages'][-1]['tool_call_id']=='call_1'
            packets=[{'choices':[{'index':0,'delta':{'content':'Read the fixture successfully.'},'finish_reason':'stop'}]}]
        packets.append({'choices':[],'usage':{'prompt_tokens':100,'completion_tokens':20}})
        return httpx.Response(200,headers={'content-type':'text/event-stream'},content=''.join('data: '+json.dumps(p)+'\n\n' for p in packets)+'data: [DONE]\n\n')
    class Native(HTTPProvider):
        def __init__(self,p):self.config=p;self.client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    s=new_session(home,'Get fixture documentation',unified_config(cfg),root,execution='unified')
    try:
        r=await Engine(s,lambda p,_:Native(p)).run();assert r.stop_reason=='conversation_complete',r
        assert seen==['https://docs.example/stream'] and r.usage['calls']==2
        assert 'Read the fixture successfully.' in r.answer
        assert any(e['kind']=='conversation.delta' for e in s.events())
    finally:s.close()

@pytest.mark.asyncio
async def test_native_incomplete_stream_never_executes_partial_tool(setup,monkeypatch):
    root,home,cfg=setup;seen=docs(monkeypatch);cfg.provider.streaming=True
    def handler(req):
        p={'choices':[{'index':0,'delta':{'tool_calls':[{'index':0,'id':'incomplete','function':{'name':'web_fetch','arguments':'{"url":"https://docs.example/incomplete"}'}}]},'finish_reason':None}]}
        return httpx.Response(200,headers={'content-type':'text/event-stream'},content='data: '+json.dumps(p)+'\n\n')
    class Native(HTTPProvider):
        def __init__(self,p):self.config=p;self.client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    s=new_session(home,'Get fixture documentation',unified_config(cfg),root,execution='unified')
    try:
        r=await Engine(s,lambda p,_:Native(p)).run();assert r.stop_reason!='conversation_complete';assert seen==[]
    finally:s.close()
