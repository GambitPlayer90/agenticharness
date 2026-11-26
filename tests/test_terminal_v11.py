"""Integration tests for the maintained V1.1 frontend and streaming transport."""
from __future__ import annotations
import asyncio
import json
import os
from pathlib import Path
import httpx
import pytest
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from prompt_toolkit.data_structures import Size
from aarsa.config import Config,ProviderConfig,with_mode
from aarsa.engine import Engine,new_session
from aarsa.providers import HTTPProvider
from aarsa.runtime import ThreadedSessionController
from aarsa.workspace import WorkspaceError,Workspace,project_config,discover_project
from aarsa.profiles import Profiles
from aarsa.provider_setup import setup_custom_provider
from aarsa.terminal import TerminalApp
from aarsa.store import Store
from aarsa.conversation import is_conversation

class Output(DummyOutput):
    def __init__(self,rows=35,cols=110):self.size=Size(rows=rows,columns=cols)
    def get_size(self):return self.size

async def until(fn,timeout=5):
    async with asyncio.timeout(timeout):
        while not fn():await asyncio.sleep(.015)

def rendered(app):
    size=app.app.output.get_size();s=app.app.renderer.last_rendered_screen
    if not s:return ''
    return '\n'.join(''.join(s.data_buffer[y][x].char for x in range(size.columns)) for y in range(size.rows))

@pytest.fixture
def fixture(tmp_path):
    root=tmp_path/'project';root.mkdir();(root/'foundry.toml').write_text('[profile.default]\n');(root/'Vault.sol').write_text('contract Vault {}')
    return tmp_path/'sessions',root,with_mode(Config(provider=ProviderConfig(kind='demo',model='fixture')),'direct')

@pytest.mark.asyncio
async def test_home_greeting_never_snapshots_or_runs_rsa(tmp_path,monkeypatch):
    home=tmp_path/'home';home.mkdir();(home/'private.txt').write_text('secret contents');state=home/'.local/state/aarsa'
    monkeypatch.setenv('HOME',str(home))
    cfg=Config(provider=ProviderConfig(kind='demo',model='offline-fixture'))
    assert is_conversation('hi buddy') and not is_conversation('hi buddy, inspect this repo')
    with pytest.raises(WorkspaceError,match='authorized project'):new_session(state,'inspect',cfg,home)
    with create_pipe_input() as inp:
        app=TerminalApp(state,home,cfg,input=inp,output=Output())
        task=asyncio.create_task(app.run_async())
        try:
            await until(lambda:'No project selected' in rendered(app))
            inp.send_text('hi buddy\r');await until(lambda:'Session ' in app.log.text,8)
            s=app.controller.store
            assert s.meta('execution')=='unified' and s.meta('baseline') is None and not s.candidates()
            assert s.usage()['calls']==1 and not any('private.txt' in str(e) for e in s.events())
            assert s.info()['result']['stop_reason']=='conversation_complete'
            inp.send_text('/agent Inspect the repository\r');await until(lambda:'Choose a project' in app.log.text)
            assert s.path==app.controller.store.path
            inp.send_text('\x11');await task
        finally:
            if not task.done():app.app.exit();await task

def test_nested_state_excluded_from_snapshot_and_patch(fixture):
    _,root,cfg=fixture;home=root/'state'/'aarsa';home.mkdir(parents=True);(home/'private.txt').write_text('state')
    # Same basename outside the exact state subtree is not excluded.
    (root/'other'/'aarsa').mkdir(parents=True);(root/'other'/'aarsa'/'test.txt').write_text('project')
    s=new_session(home,'inspect',cfg,root)
    try:
        baseline=s.meta('baseline');assert 'other/aarsa/test.txt' in baseline and not any(k.startswith('state/aarsa/') for k in baseline)
        from aarsa.workspace import safe_path
        with pytest.raises(WorkspaceError):safe_path(root,'state/aarsa/anything',Config.model_validate(s.info()['config']).tools.ignore)
        assert discover_project(root/'other')==root
    finally:s.close()

class Chunks(httpx.AsyncByteStream):
    def __init__(self,chunks,delay=0):self.chunks=chunks;self.delay=delay
    async def __aiter__(self):
        for i,c in enumerate(self.chunks):
            if i and self.delay:await asyncio.sleep(self.delay)
            yield c

@pytest.mark.asyncio
@pytest.mark.parametrize('kind,payload,expected',[
    ('openai',[{'choices':[{'index':0,'delta':{'content':'Hello '}}]}, {'choices':[{'index':0,'delta':{'reasoning_content':'HIDDEN','content':'world'},'finish_reason':'stop'}], 'usage':{'prompt_tokens':15,'completion_tokens':7}}],'Hello world'),
    ('responses',[{'type':'response.output_text.delta','delta':'Hello '},{'type':'response.output_text.delta','delta':'world'},{'type':'response.completed','response':{'usage':{'input_tokens':15,'output_tokens':7}}}],'Hello world'),
    ('anthropic',[{'type':'message_start','message':{'usage':{'input_tokens':15}}},{'type':'content_block_delta','delta':{'type':'text_delta','text':'Hello '}},{'type':'content_block_delta','delta':{'type':'thinking_delta','thinking':'HIDDEN'}},{'type':'content_block_delta','delta':{'type':'text_delta','text':'world'}},{'type':'message_delta','usage':{'output_tokens':7}},{'type':'message_stop'}],'Hello world'),
])
async def test_sse_dialects_and_usage(kind,payload,expected,monkeypatch):
    monkeypatch.setenv('TEST_KEY','not-a-real-key');p=HTTPProvider(ProviderConfig(kind=kind,model='mock',key_env='TEST_KEY'))
    await p.client.aclose();data=b''.join(('data: '+json.dumps(x)+'\n\n').encode() for x in payload)
    def request(req):
        assert json.loads(req.content)['stream'] is True
        assert req.headers.get('authorization')=='Bearer not-a-real-key' or req.headers.get('x-api-key')=='not-a-real-key'
        return httpx.Response(200,headers={'content-type':'text/event-stream'},stream=Chunks([data[:21],data[21:77],data[77:]]))
    p.client=httpx.AsyncClient(transport=httpx.MockTransport(request));deltas=[]
    try:
        result=await p.stream('system','prompt',256,5,deltas.append)
        assert result.text==''.join(deltas)==expected and (result.input_tokens,result.output_tokens)==(15,7)
    finally:await p.close()

@pytest.mark.asyncio
async def test_stream_early_disconnect_is_not_completed(monkeypatch):
    p=HTTPProvider(ProviderConfig(model='mock'));await p.client.aclose()
    p.client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(200,headers={'content-type':'text/event-stream'},stream=Chunks([b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n']))));d=[]
    try:
        with pytest.raises(RuntimeError,match='before completion'):await p.stream('s','p',256,5,d.append)
        assert d==['partial']
    finally:await p.close()

@pytest.mark.asyncio
async def test_real_stream_visible_before_completion_and_one_answer(fixture,monkeypatch):
    home,root,cfg=fixture;cfg.provider=ProviderConfig(kind='openai',model='mock',base_url='https://fixture.example/v1',key_env='TEST_KEY');monkeypatch.setenv('TEST_KEY','fixture-key')
    class Mock(HTTPProvider):
        def __init__(self,p):
            self.config=p;first=b'data: {"choices":[{"delta":{"content":"First visible words"}}]}\n\n';last=b'data: {"choices":[{"delta":{"content":" then final."},"finish_reason":"stop"}],"usage":{"prompt_tokens":20,"completion_tokens":9}}\n\ndata: [DONE]\n\n'
            self.client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r:httpx.Response(200,headers={'content-type':'text/event-stream'},stream=Chunks([first,last],delay=.7))))
    controller=ThreadedSessionController(home,root,cfg,lambda s:Engine(s,lambda p,r:Mock(p)))
    with create_pipe_input() as inp:
        app=TerminalApp(home,root,cfg,controller=controller,input=inp,output=Output());task=asyncio.create_task(app.run_async())
        try:
            await until(lambda:app.app.is_running);inp.send_text('/chat hello\r')
            await until(lambda:'First visible words' in app.log.text)
            assert controller.running and 'then final.' not in app.log.text
            await until(lambda:'then final.' in app.log.text and not app._live)
            assert app.log.text.count('First visible words')==1
            assert controller.store.info()['result']['answer']=='First visible words then final.'
            assert controller.store.usage()['tokens']==29
            inp.send_text('\x11');await task
        finally:
            if not task.done():app.app.exit();await task

@pytest.mark.asyncio
async def test_palette_session_browser_workspace_and_scroll(fixture):
    home,root,cfg=fixture
    with create_pipe_input() as inp:
        app=TerminalApp(home,root,cfg,input=inp,output=Output(30,100));task=asyncio.create_task(app.run_async())
        try:
            await until(lambda:app.app.is_running and bool(app.files))
            inp.send_text('/');await until(lambda:'/agents' in rendered(app) or '/agent' in rendered(app));assert app.palette_visible()
            inp.send_text('mod');await until(lambda:app.entry.text=='/mod');inp.send_text('\t');await until(lambda:app.entry.text.startswith('/mode') or app.entry.text.startswith('/model'))
            app.entry.buffer.reset();inp.send_text('Inspect @Va');await until(lambda:app.palette_visible() and app.palette_matches()[0][0]=='@Vault.sol');inp.send_text('\t');await until(lambda:'@Vault.sol' in app.entry.text)
            app.entry.buffer.reset();inp.send_text('/agent Inspect workspace\r');await until(lambda:'Session ' in app.log.text and not app._live,10);ident=app.controller.store.path.name
            inp.send_text('/genealogy\r');await until(lambda:app.modal=='picker');assert 'Parents:' in app.picker_matches()[0][2] and 'CHILDREN' in app.picker_matches()[0][2]
            inp.send_text('\x1b');await until(lambda:app.modal is None);inp.send_text('/sessions\r');await until(lambda:app.modal=='picker' and app.picker_matches()[0][0]==ident)
            inp.send_text('Inspect workspace\r');await until(lambda:app.modal is None and 'Saved session' in app.log.text)
            assert app.controller.store.path.name==ident and not app.controller.running
            app.transcript.follow=False;app.log.buffer.cursor_position=0;app.write('new event');assert app.log.buffer.cursor_position==0
            inp.send_text('\x11');await task
        finally:
            if not task.done():app.app.exit();await task

def test_provider_profiles_no_plaintext_and_restore(tmp_path,monkeypatch):
    cfg=setup_custom_provider(Config(),'https://example.invalid/v1','fixture-model','private-fixture-key');p=Profiles(tmp_path);ident=p.save(cfg.provider)
    assert 'private-fixture-key' not in p.path.read_text() and p.path.stat().st_mode&0o777==0o600
    monkeypatch.delenv(cfg.provider.key_env,raising=False)
    restored=p.restore(Config());assert restored.provider.model=='fixture-model' and not os.getenv(restored.provider.key_env)
    other=ProviderConfig(model='explicit-override');assert p.restore(Config(provider=other)).provider==other
    assert p.select(ident,Config()).provider==cfg.provider

@pytest.mark.asyncio
@pytest.mark.parametrize('rows,cols',[(40,120),(24,80),(16,55)])
async def test_compact_home_and_palette_fit(fixture,rows,cols):
    home,root,cfg=fixture
    with create_pipe_input() as inp:
        app=TerminalApp(home,root,cfg,input=inp,output=Output(rows,cols));task=asyncio.create_task(app.run_async())
        try:
            await until(lambda:'AARSA' in rendered(app));assert 'No active population' not in rendered(app) and 'RSA Generation' not in rendered(app)
            inp.send_text('/');await until(lambda:app.palette_visible());assert 'Window too small' not in rendered(app)
            inp.send_text('\x1b');await until(lambda:not app.palette_visible());inp.send_text('\x11');await task
        finally:
            if not task.done():app.app.exit();await task
