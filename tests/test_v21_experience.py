"""V2.1 user-reported failures and everyday execution contracts.
No real LLM or search requests; use real keyboard input and HTTP mock transport.
"""
from __future__ import annotations
import asyncio
import json
import os
import time
from pathlib import Path
import httpx
import pytest
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from prompt_toolkit.data_structures import Size
from aarsa.config import Config, ProviderConfig, BudgetConfig, ToolConfig, with_mode
from aarsa.routing import choose_route, interactive_config
from aarsa.engine import Engine,new_session
from aarsa.budget import Budget,BudgetExhausted
from aarsa.providers import HTTPProvider,Completion,call
from aarsa.terminal import TerminalApp
from aarsa.runtime import ThreadedSessionController
from aarsa.ui_preferences import Preferences
from aarsa.context import compile_prompt,compact_parent
from aarsa.memory import history_packet
from aarsa.web_search import search
from aarsa.toolchain import discover_tools
from aarsa.schema import Candidate

class Output(DummyOutput):
    def get_size(self):return Size(rows=32,columns=112)

async def until(predicate,seconds=10):
    async with asyncio.timeout(seconds):
        while not predicate():await asyncio.sleep(.015)

@pytest.fixture
def project(tmp_path):
    root=tmp_path/'project';root.mkdir();(root/'sample.txt').write_text('example source\n');(root/'pyproject.toml').write_text('[project]\nname="fixture"\nversion="0.0.1"\n')
    cfg=Config(provider=ProviderConfig(kind='demo',model='fixture',base_url='https://v21-fixture.invalid/v1'),budget=BudgetConfig(calls=80,tokens=500000,seconds=25,output_tokens=1024))
    cfg.interactive.min_request_interval=0
    return root,tmp_path/'sessions',cfg

@pytest.mark.parametrize('message,lane',[
    ('hi buddy','conversation'),('What is RSA?','conversation'),('so what happened','conversation'),
    ('we are gonna do a smart contract bug bounty hunt, are you ready?','conversation'),
    ('We are going to do a smart contract bug bounty hunt','conversation'),
    ('What have you found so far?','conversation'),('Can you explain how RSA works?','conversation'),
    ('Explain this function','agent'),('Inspect this repo','agent'),('Can you read this file?','agent'),
    ('Perform a comprehensive security audit of this repository','rsa'),
    ('Find vulnerabilities in this contract','rsa'),('Please audit this smart contract','rsa'),
    ('Search the web for Foundry documentation','web'),('Find my installed auditing tools','tools'),
])
def test_route_examples(message,lane):assert choose_route(message).lane==lane

def test_interactive_policies_and_explicit_controls(project):
    root,home,cfg=project
    normal=interactive_config(cfg,choose_route('Inspect this repo'))
    assert normal.rsa.population==normal.rsa.generations==1 and not normal.selection.comparative and not normal.verify.adversarial
    hard=interactive_config(cfg,choose_route('Perform a comprehensive security audit'))
    assert hard.rsa.population==3 and hard.rsa.max_population==5 and hard.rsa.generations==3
    assert hard.budget.calls<=40 and hard.budget.concurrency<=2 and hard.context.max_tokens<=24000
    assert hard.budget.role_calls['scout']==4 and hard.budget.role_calls['review']==6
    full=interactive_config(with_mode(cfg,'deep'),choose_route('x',explicit='rsa'),explicit=True)
    assert full.rsa.population==8 and full.rsa.generations==6
    cfg.interactive.manual_scale=True
    assert interactive_config(cfg,choose_route('x',explicit='rsa')).rsa.population==cfg.rsa.population
    assert with_mode(cfg,'adaptive').interactive.manual_scale is False

@pytest.mark.asyncio
async def test_keyboard_backspace_esc_and_ordinary_conversation(project):
    root,home,cfg=project
    # A legacy user preference must not resurrect the bug.
    home.mkdir();Preferences(home).save(keys={'help':'c-h'})
    with create_pipe_input() as inp:
        app=TerminalApp(home,root,cfg,input=inp,output=Output());run=asyncio.create_task(app.run_async())
        try:
            await until(lambda:app.app.is_running)
            inp.send_text('hello\x08');await until(lambda:app.entry.text=='hell');assert app.modal is None
            inp.send_text('\x7f');await until(lambda:app.entry.text=='hel');assert app.modal is None
            app.entry.buffer.reset();inp.send_text('/provider\r');await until(lambda:app.modal=='provider')
            inp.send_text('\x1b');await until(lambda:app.modal is None and app.app.layout.has_focus(app.entry))
            inp.send_text('/help\r');await until(lambda:app.modal=='picker')
            inp.send_text('\x1b');await until(lambda:app.modal is None and app.app.layout.has_focus(app.entry))
            for message in ('Hi buddy','We are gonna do a smart contract bug bounty hunt, are you ready?','so what happened'):
                old=app.controller.store.path if app.controller.store else None
                inp.send_text(message+'\r')
                await until(lambda:app.controller.store is not None and app.controller.store.path!=old and not app._live and app.controller.store.info()['status']=='complete')
                s=app.controller.store
                assert s.meta('execution')=='unified' and s.meta('baseline') is None and not s.candidates()
                assert s.usage()['calls']==1
            assert len(app.controller.history)==6
            inp.send_text('/agent Inspect this project\r')
            await until(lambda:app.controller.store and app.controller.store.meta('execution')=='investigation' and not app._live and app.controller.store.info()['status']=='complete')
            assert len(app.controller.store.candidates())==1
            assert 'Offline fixture inspected' in app.log.text and 'Workspace snapshot' in app.log.text
            inp.send_text('what have you found so far?\r')
            await until(lambda:app.controller.store and app.controller.store.meta('execution')=='unified' and not app._live)
            assert app.controller.store.meta('last_investigation')['answer'].startswith('Offline fixture inspected')
            assert app.controller.store.usage()['calls']==1
            inp.send_text('\x11');await run
        finally:
            if not run.done():app.app.exit();await run

@pytest.mark.asyncio
async def test_context_rejection_and_throttling_are_budgeted(project):
    root,home,cfg=project;cfg.provider=ProviderConfig(model='mock',base_url='https://v21-retry.invalid/v1',max_attempts=2,retry_base_seconds=.01)
    s=new_session(home,'test',cfg,root,execution='conversation');b=Budget(s,cfg.budget);p=HTTPProvider(cfg.provider);await p.client.aclose();sent=[];times=[]
    def handle(req):
        times.append(time.monotonic());payload=json.loads(req.content);sent.append(payload['messages'][-1]['content'])
        if len(sent)==1:return httpx.Response(400,json={'error':{'code':'context_length_exceeded'}})
        if len(sent)==2:return httpx.Response(429,headers={'Retry-After':'.06'})
        return httpx.Response(200,json={'choices':[{'message':{'content':'success'},'finish_reason':'stop'}],'usage':{'prompt_tokens':10,'completion_tokens':2}})
    p.client=httpx.AsyncClient(transport=httpx.MockTransport(handle))
    try:
        res=await call(p,b,'worker','system','x'*4000,256,rebuild=lambda old:'x'*300)
        assert res.text=='success' and [len(x) for x in sent]==[4000,300,300] and times[2]-times[1]>=.05
        assert s.usage()['calls']==3 and s.usage()['reported_tokens']==12 and s.usage()['reserved_tokens']>0
        assert any(e['kind']=='context.compacted' for e in s.events())
        assert any(e['kind']=='provider.retry' for e in s.events())
    finally:await p.close();s.close()

@pytest.mark.asyncio
async def test_exhaustion_preserves_observations_and_no_fake_answer(project):
    root,home,cfg=project;cfg=with_mode(cfg,'direct');cfg.budget.calls=1;cfg.verify.enabled=False
    class Partial:
        def __init__(self,p):self.config=p
        async def close(self):pass
        async def complete(self,*args):return Completion(json.dumps({'actions':[{'name':'read','args':{'path':'sample.txt'}}],'answer':'fetching source now','done':False}),80,30)
    s=new_session(home,'inspect',cfg,root)
    try:
        result=await Engine(s,lambda p,r:Partial(p)).run();assert result.usage['calls']==1
        assert result.answer!='fetching source now' and 'sample.txt' in result.answer
        assert 'before a complete' in result.answer and s.candidates()[0].last_activity=='fetching source now'
        assert s.info()['status']=='complete'
        assert any(e['kind']=='budget.denied' for e in s.events())
    finally:s.close()

@pytest.mark.asyncio
async def test_shared_role_ceiling_does_not_exhaust_worker(project):
    root,home,cfg=project;cfg.budget.role_calls={'scout':1};s=new_session(home,'test',cfg,root,execution='conversation');b=Budget(s,cfg.budget)
    try:
        b.reserve('scout','small',256,cfg.provider)
        with pytest.raises(BudgetExhausted) as e:b.reserve('scout','small',256,cfg.provider)
        assert e.value.reason=='role_limit' and b.can_call('worker') and not b.can_call('scout')
        b.reserve('worker','small',256,cfg.provider)
        assert s.usage()['calls']==2
    finally:s.close()

def test_compaction_preserves_parent_identity_and_original_history():
    p={'id':'parent','packet_evidence':'E-123','answer':'A'*5000,'hypotheses':[{'claim':'withdrawal rounding','status':'open','evidence':['E-proof']}]}
    compact=compact_parent(p,'withdrawal');assert compact['packet_evidence']=='E-123' and 'E-proof' in compact['hypotheses'][0]['evidence'] and len(p['answer'])==5000
    base={'role':'worker','task':'withdrawal','parents':[p]};obs=[{'id':'E-proof','artifact':'hash','source':'withdrawal','priority':10,'preview':'Z'*1000},{'id':'E-noise','artifact':'other','source':'noise','preview':'x'*8000}]
    out,_=compile_prompt(base,obs,4000,10000,'s',estimate=len);obj=json.loads(out)
    assert obj['parents'][0]['packet_evidence']=='E-123' and 'preview' in obj['observations'][0] and 'preview' not in obj['observations'][1]
    history=[{'role':'user','content':'old decision: preserve rounding'},{'role':'assistant','content':'A'*15000},{'role':'user','content':'latest question'}]
    packet=json.loads(history_packet(history,'rounding?', 's',3000,len));assert packet['message']=='rounding?' and any('old decision' in x['content'] for x in packet['history']) and len(history[1]['content'])==15000

@pytest.mark.asyncio
async def test_search_real_adapter_contract_cache_and_key_boundary(project,monkeypatch):
    root,home,cfg=project;cfg.tools.web_search_provider='brave';monkeypatch.setenv('BRAVE_SEARCH_API_KEY','fixture-search-key')
    s=new_session(home,'test',cfg,root,execution='conversation');b=Budget(s,cfg.budget);requests=[]
    def mock(req):
        requests.append(req);assert req.headers['X-Subscription-Token']=='fixture-search-key';assert req.url.params['q']=='Foundry documentation'
        return httpx.Response(200,json={'web':{'results':[{'title':'Docs','url':'https://example.org/docs','description':'Observed snippet'},{'url':'javascript:bad'}]}})
    try:
        t=httpx.MockTransport(mock);record=await search(s,cfg.tools,b,'Foundry documentation',transport=t)
        assert len(record['results'])==1 and record['results'][0]['url']=='https://example.org/docs'
        assert (await search(s,cfg.tools,b,'Foundry documentation',transport=t))['cached'] and len(requests)==1
        assert s.usage()['calls']==0
    finally:s.close()

def test_tool_discovery_never_executes(tmp_path,monkeypatch):
    folder=tmp_path/'bin';folder.mkdir();f=folder/'forge';f.write_text('#!/bin/sh\ntouch '+str(tmp_path/'executed'));f.chmod(0o755);monkeypatch.setenv('PATH',str(folder))
    rows=discover_tools(ToolConfig(),['forge']);assert rows[0]['path']==str(f) and not rows[0]['allowed'];assert not (tmp_path/'executed').exists()

@pytest.mark.asyncio
async def test_user_shell_isolated_and_zero_llm_calls(project):
    root,home,cfg=project;cfg.tools.execution='trusted';cfg.tools.allowed_commands=['bash']
    s=new_session(home,'printf shell-ok; printf changed > sample.txt',interactive_config(cfg,choose_route('x',explicit='shell')),root,execution='shell')
    try:
        result=await Engine(s).run();assert 'shell-ok' in result.answer and result.usage['calls']==0
        assert (root/'sample.txt').read_text()=='example source\n' and s.candidate(result.selected).changes
    finally:s.close()

@pytest.mark.asyncio
async def test_odsa_action_schedule_is_bounded(project):
    root,home,cfg=project;cfg=interactive_config(with_mode(cfg,'odsa'),choose_route('Audit this project'),explicit=True);cfg.verify.adversarial=False
    s=new_session(home,'inspect',cfg,root)
    try:
        result=await Engine(s).run();actions=[e['data']['action'] for e in s.events(limit=2000) if e['kind']=='odsa.action']
        assert actions[:2]==['discover','accept'] and result.answer.startswith('Offline fixture inspected') and result.usage['calls']<=cfg.budget.calls
        assert result.stop_reason=='orchestrator_accepted'
    finally:s.close()

@pytest.mark.asyncio
async def test_continue_reuses_saved_workspace_and_usage(project):
    root,home,cfg=project;cfg=with_mode(cfg,'direct');cfg.budget.calls=1;cfg.verify.enabled=False
    c=ThreadedSessionController(home,root,cfg)
    try:
        first=await c.start('inspect');sid=first.session
        await until(lambda:c.store is not None)
        before=c.store.usage()['calls'];assert before==1 and first.stop_reason=='budget_exhausted'
        initial_ids={x.id for x in c.store.candidates()}
        # Original project changes do not change the pinned snapshot.
        (root/'sample.txt').write_text('changed after the run')
        result=await (await c.continue_run(sid,8,100000,30))
        assert result.session==sid and result.usage['calls']>before
        assert initial_ids<={x.id for x in c.store.candidates()}
        assert len([e for e in c.store.events(limit=5000) if e['kind']=='workspace.snapshot'])==1
        assert c.config.budget.calls==1 and c.config.rsa.generations==1
    finally:await c.stop();c.close()

@pytest.mark.asyncio
async def test_gateway_explicit_stream_unsupported_falls_back(project):
    root,home,cfg=project;cfg.provider=ProviderConfig(model='mock',base_url='https://v21-stream.invalid/v1',max_attempts=1)
    s=new_session(home,'test',cfg,root,execution='conversation');p=HTTPProvider(cfg.provider);await p.client.aclose();seen=[]
    def handle(req):
        payload=json.loads(req.content);seen.append(payload.get('stream',False))
        if payload.get('stream'):return httpx.Response(400,json={'error':'stream not supported'})
        return httpx.Response(200,json={'choices':[{'message':{'content':'completed reply'},'finish_reason':'stop'}],'usage':{'prompt_tokens':10,'completion_tokens':4}})
    p.client=httpx.AsyncClient(transport=httpx.MockTransport(handle))
    try:
        r=await call(p,Budget(s,cfg.budget),'conversation','system','message',256,on_delta=lambda x:None)
        assert r.text=='completed reply' and seen==[True,False] and s.usage()['calls']==2
        assert any(e['kind']=='provider.stream_fallback' for e in s.events())
    finally:await p.close();s.close()
