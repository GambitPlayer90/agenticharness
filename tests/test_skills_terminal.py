import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from aarsa.config import Config, SkillConfig, ProviderConfig, with_mode
from aarsa.skills import discover, instruction_packets
from aarsa.engine import Engine, new_session
from aarsa.workspace import Workspace
from aarsa.tools import ToolRunner
from aarsa.schema import Action
from aarsa.budget import Budget
from aarsa.providers import DemoProvider, Completion
from aarsa.session import branch_session
from aarsa.terminal import TerminalApp
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from prompt_toolkit.data_structures import Size

@pytest.fixture
def installed(tmp_path):
    agents=tmp_path/'.agents'; skills=agents/'skills'; package=skills/'audit'; package.mkdir(parents=True)
    doc=package/'SKILL.md';doc.write_text('---\nname: audit\ndescription: >\n  Inspect invariants\n  and assumptions\n---\nUse the AUDIT_MARKER and check references.\n')
    (package/'references').mkdir();(package/'references'/'rules.md').write_text('Original reference')
    (package/'.env').write_text('DO_NOT_LOAD'); (package/'credentials.txt').write_text('DO_NOT_LOAD')
    external=tmp_path/'external';external.mkdir(); (external/'SKILL.md').write_text('---\nname: review\ndescription: independent review\n---\nReview instructions')
    (skills/'review').symlink_to(external,target_is_directory=True)
    (package/'outside.md').symlink_to(external/'SKILL.md')
    root=tmp_path/'workspace';root.mkdir();(root/'example.txt').write_text('example')
    cfg=with_mode(Config(provider=ProviderConfig(kind='demo',model='offline-fixture'),skills=SkillConfig(roots=[str(agents)])),'direct')
    return agents,package,root,tmp_path/'sessions',cfg

def test_discover_only_packages_and_linked_roots(installed):
    agents,package,*_=installed;cat=discover([str(agents)])
    assert [x.id for x in cat.skills]==['audit','review'];assert cat.resolve('audit').description=='Inspect invariants and assumptions'
    assert [x.id for x in cat.search('independent review')]==['review']

@pytest.mark.asyncio
async def test_pinned_skills_and_read_scope(installed):
    agents,package,root,home,cfg=installed;cfg.skills.active=['audit'];s=new_session(home,'inspect',cfg,root)
    try:
        assert len(s.meta('skills'))==1; files=s.meta('skills')[0]['files'];assert set(files)=={'SKILL.md','references/rules.md'}
        (package/'SKILL.md').write_text('CHANGED');(package/'references'/'rules.md').write_text('changed')
        assert 'AUDIT_MARKER' in instruction_packets(s)[0]['instructions']
        w=Workspace(s,cfg.tools); checkout=s.path/'test-checkout';w.checkout(checkout)
        runner=ToolRunner(s,w,checkout,'w',Budget(s,cfg.budget))
        rec=await runner.action(Action(name='skill_read',args={'skill':'audit','path':'references/rules.md'}));assert rec['preview']=='Original reference'
        for skill,path in [('audit','../outside.md'),('audit','.env'),('review','SKILL.md')]:
            assert 'error' in await runner.action(Action(name='skill_read',args={'skill':skill,'path':path}))
        branch=branch_session(home,s,'branch');assert 'AUDIT_MARKER' in instruction_packets(branch)[0]['instructions'];branch.close()
    finally:s.close()

@pytest.mark.asyncio
async def test_engine_receives_only_selected_skills(installed):
    _,_,root,home,cfg=installed;cfg.skills.active=['audit'];s=new_session(home,'inspect',cfg,root);prompts=[]
    class Provider(DemoProvider):
        async def complete(self,system,prompt,*args):
            d=json.loads(prompt)
            if d['role']=='worker':
                prompts.append(d);assert 'AUDIT_MARKER' in d['user_enabled_skills'][0]['instructions'];assert len(d['user_enabled_skills'])==1
                if d['turn']==1:return Completion(json.dumps({'actions':[{'name':'skill_read','args':{'skill':'audit','path':'references/rules.md'}}],'done':False}),100,50)
                assert any(x.get('preview')=='Original reference' for x in d['observations'])
                return Completion(json.dumps({'answer':'skill applied','done':True}),100,50)
            return await super().complete(system,prompt,*args)
    try:
        result=await Engine(s,lambda p,r:Provider(p)).run();assert result.answer=='skill applied' and len(prompts)==2
    finally:s.close()

class Output(DummyOutput):
    def get_size(self):return Size(rows=35,columns=110)

async def until(predicate,timeout=4):
    async with asyncio.timeout(timeout):
        while not predicate():await asyncio.sleep(.02)

@pytest.mark.asyncio
async def test_actual_terminal_picker_run_and_quit(installed):
    _,_,root,home,cfg=installed
    with create_pipe_input() as inp:
        app=TerminalApp(home,root,cfg,input=inp,output=Output())
        task=asyncio.create_task(app.run_async())
        try:
            await until(lambda:app.app.is_running and app.controller.skill_catalog is not None)
            inp.send_text('/skills\r');await until(lambda:app.modal=='skills')
            inp.send_text('audit');await until(lambda:app.skill_search.text=='audit');assert len(app.skill_matches())==1
            inp.send_text('\r');await until(lambda:app.controller.config.skills.active==['audit'])
            inp.send_text('\x1b');await until(lambda:app.modal is None)
            inp.send_text('Inspect the workspace\r');await until(lambda:app.controller.task is not None)
            await until(lambda:app.controller.task.done() and 'Session ' in app.log.text,8)
            assert app.controller.store.meta('skills')[0]['id']=='audit';assert app.controller.store.info()['status']=='complete'
            inp.send_text('\x11');await asyncio.wait_for(task,4)
        finally:
            if not task.done():app.app.exit();await asyncio.wait_for(task,4)

@pytest.mark.asyncio
async def test_terminal_provider_keys_and_input_during_engine_work(installed,monkeypatch):
    import os,time
    from aarsa.runtime import ThreadedSessionController
    _,_,root,home,cfg=installed
    class Slow(DemoProvider):
        async def complete(self,*args):
            time.sleep(.2);await asyncio.sleep(10);return await super().complete(*args)
    c=ThreadedSessionController(home,root,cfg,lambda s:Engine(s,lambda p,r:Slow(p)))
    with create_pipe_input() as inp:
        app=TerminalApp(home,root,cfg,input=inp,output=Output(),controller=c);task=asyncio.create_task(app.run_async())
        try:
            await until(lambda:app.app.is_running)
            inp.send_text('/provi\t');await until(lambda:app.entry.text=='/provider ')
            inp.send_text('\r');await until(lambda:app.modal=='provider')
            assert set(app.provider_fields)=={'base_url','model','secret'}
            # Actual keyboard input, not direct invocation of save.
            inp.send_text('https://gateway.example/v1\r');await until(lambda:app.app.layout.has_focus(app.provider_fields['model']))
            inp.send_text('vendor/model:free\r');await until(lambda:app.app.layout.has_focus(app.provider_fields['secret']))
            inp.send_text('secret-fixture\r');await until(lambda:app.modal is None)
            key_env=c.config.provider.key_env
            try:
                assert c.config.provider.model=='vendor/model:free'
                assert c.config.provider.base_url=='https://gateway.example/v1'
                assert os.environ[key_env]=='secret-fixture';assert 'secret-fixture' not in app.log.text and 'secret-fixture' not in c.config.model_dump_json()
            finally:pass
            inp.send_text('Inspect\r');await until(lambda:c.store is not None and c.store.usage()['calls']>0)
            t=time.perf_counter();inp.send_text('new steering instruction');await until(lambda:app.entry.text=='new steering instruction',1)
            print(f'Pipe-input to editable composer: {(time.perf_counter()-t)*1000:.1f} ms (test environment)')
            assert time.perf_counter()-t<.5 and c.running
            inp.send_text('\r');await until(lambda:'Message queued' in app.log.text)
            assert list(app.queue)==['new steering instruction'] and not c.store.meta('steering',[])
            inp.send_text('/steer explicit direction\r');await until(lambda:'Steering queued' in app.log.text)
            await until(lambda:c.store.meta('steering',[])==['explicit direction'])
            inp.send_text('\x03');await until(lambda:not c.running)
            assert c.store.info()['status']=='interrupted'
            monkeypatch.delenv(key_env,raising=False)
            inp.send_text('\x11');await asyncio.wait_for(task,4)
        finally:
            if not task.done():app.app.exit();await asyncio.wait_for(task,4)
