"""Local runtime integration tests. Fixture binaries are not real EVM tools."""
from __future__ import annotations
import asyncio
import json
import os
import sys
from pathlib import Path
import pytest
from aarsa.config import Config, MCPServerConfig, PolicyConfig
from aarsa.engine import new_session, Engine
from aarsa.budget import Budget
from aarsa.workspace import Workspace
from aarsa.tools import ToolRunner
from aarsa.cartridges import load_cartridge
from aarsa.schema import Action
from aarsa.experiments import campaign, interpret
from aarsa.campaign_lifecycle import lcov_summary
from aarsa.calibration import CalibrationRegistry, adjudicate, effective_rows, calibration_report, baseline_identity
from aarsa.metareasoning import InvestigationAction, Cost, Outcome, BayesianPolicy
from aarsa.predicate_logic import make_script, classify
from aarsa.program_analysis import enrich, structural_cfg
from aarsa.session import inspect
from test_v6 import fixture as setup


def runner_fixture(tmp_path, commands=('bash','python3')):
    root,home,cfg=setup(tmp_path)
    cfg.cartridge='security';cfg.tools.execution='trusted';cfg.tools.allowed_commands=list(commands);cfg.tools.timeout=15
    return root,home,cfg

def open_runner(root,home,cfg):
    s=new_session(home,'Authorized local fixture',cfg,root)
    w=Workspace(s,Config.model_validate(s.info()['config']).tools);checkout=s.path/'checkout';w.checkout(checkout)
    r=ToolRunner(s,w,checkout,'fixture',Budget(s,cfg.budget),domain_tools=load_cartridge('security').tools)
    return s,r

async def test_background_command_observation_and_guard(tmp_path):
    root,home,cfg=runner_fixture(tmp_path);s,r=open_runner(root,home,cfg)
    try:
        job=await r.runtime.action({'op':'start','argv':['bash','-c','sleep .25; printf hello']})
        with pytest.raises(RuntimeError,match='active managed job'):await r.run(['bash','-c','true'])
        row=await r.runtime.action({'op':'wait','id':job['id'],'seconds':3})
        assert row['status']=='finished' and row['exit_code']==0
        e=s.evidence(row['evidence']);assert json.loads(s.get(e.artifact))['stdout']=='hello'
        assert inspect(s,'jobs')[0]['id']==job['id']
        job=await r.runtime.action({'op':'start','argv':['bash','-c','sleep 10']})
        await asyncio.sleep(.05)
        row=await r.runtime.action({'op':'cancel','id':job['id']});assert row['status']=='cancelled'
        assert not r.runtime.busy()
    finally:await r.runtime.close();s.close()

async def test_persistent_pty_state_and_close(tmp_path):
    root,home,cfg=runner_fixture(tmp_path);s,r=open_runner(root,home,cfg)
    try:
        p=await r.runtime.action({'op':'pty_open','timeout':10})
        ident=p['id'];await r.runtime.action({'op':'pty_send','id':ident,'text':'export AARSA_FIXTURE=42\n'})
        await r.runtime.action({'op':'pty_resize','id':ident,'rows':32,'cols':100})
        await r.runtime.action({'op':'pty_send','id':ident,'text':'printf "RESULT:%s\\n" "$AARSA_FIXTURE"\n'})
        async with asyncio.timeout(3):
            while True:
                poll=await r.runtime.action({'op':'pty_poll','id':ident})
                if 'RESULT:42' in poll['output']:break
                await asyncio.sleep(.03)
        await r.runtime.action({'op':'pty_close','id':ident})
        row=await r.runtime.action({'op':'poll','id':ident})
        assert row['status'] in ('closed','exited') and s.evidence(row['evidence']).kind=='terminal_transcript'
        assert not r.runtime.busy()
    finally:await r.runtime.close();s.close()

async def test_local_mcp_protocol_and_named_tool_permissions(tmp_path):
    root,home,cfg=runner_fixture(tmp_path)
    script=tmp_path/'mcp_fixture.py';script.write_text('''import sys,json\nfor line in sys.stdin:\n m=json.loads(line);method=m.get("method")\n if "id" not in m:continue\n if method=="initialize":r={"protocolVersion":m["params"]["protocolVersion"],"capabilities":{"tools":{}}}\n elif method=="tools/list":r={"tools":[{"name":"echo","inputSchema":{"type":"object"}},{"name":"other"}]}\n elif method=="tools/call":r={"content":[{"type":"text","text":m["params"]["arguments"]["text"]}]}\n else:r={}\n print(json.dumps({"jsonrpc":"2.0","id":m["id"],"result":r}),flush=True)\n''')
    cfg.tools.mcp_servers={'fixture':MCPServerConfig(command='python3',args=[str(script)],allowed_tools=['echo'])}
    s,r=open_runner(root,home,cfg)
    try:
        from aarsa.mcp_client import mcp_tool
        listed=await mcp_tool(r,{'op':'list','server':'fixture'});assert [x['name'] for x in listed['tools']]==['echo']
        with pytest.raises(PermissionError):await mcp_tool(r,{'op':'call','server':'fixture','tool':'other'})
        result=await mcp_tool(r,{'op':'call','server':'fixture','tool':'echo','arguments':{'text':'hello'}})
        assert result['result']['content'][0]['text']=='hello'
    finally:await r.runtime.close();s.close()

async def test_echidna_managed_plan_and_corpus_capture(tmp_path):
    root,home,cfg=runner_fixture(tmp_path,('echidna',));binpath=tmp_path/'bin';binpath.mkdir();p=binpath/'echidna'
    p.write_text('''#!/usr/bin/env python3\nimport sys,json,pathlib\nif "--version" in sys.argv:print("fixture 1")\nelse:\n d=pathlib.Path(sys.argv[sys.argv.index("--corpus-dir")+1]);(d/"reproducers").mkdir(parents=True);(d/"reproducers"/"example.json").write_text("[]")\n print(json.dumps({"success":False,"seed":5,"tests":[{"name":"echidna_counter","status":"solved","testType":"property","transactions":[{"fixture":1}]}]}))\n''');p.chmod(0o755);cfg.tools.tool_dirs=[str(binpath)]
    s,r=open_runner(root,home,cfg)
    try:
        plan=await campaign(r,{'op':'prepare','tool':'echidna','target':'Counter.sol','seed':5,'runs':20,'timeout':8})
        assert plan['seed']==5 and '--corpus-dir' in plan['arguments']
        row=await campaign(r,{'op':'run_plan','id':plan['id']})
        assert row['status']=='counterexample_candidate',row
        assert len(row['details']['counterexamples'])==2 and len(row['artifacts'])==1
        path=next(iter(row['artifacts']));(r.root/path).unlink()
        restored=await campaign(r,{'op':'restore','id':row['id']});assert restored['restored']==1 and (r.root/path).read_text()=='[]'
        assert row['command'] in r.allowed
        assert 'counterexample_candidate'!=interpret('echidna',{'stdout':'{"success":false,"tests":[]}','exit_code':1})
    finally:await r.runtime.close();s.close()


def test_lcov_and_logic_are_model_relative(tmp_path):
    data='SF:Counter.sol\nDA:1,2\nDA:2,0\nBRDA:1,0,0,-\nBRDA:1,0,1,5\nend_of_record\nSF:Counter.sol\nDA:1,1\nend_of_record\n'
    assert lcov_summary(data,tmp_path)==[{'source':'Counter.sol','lines_hit':1,'lines_found':2,'branches_hit':1,'branches_found':2}]
    smt=make_script({'variables':{'a':'uint8'},'left':'a+1==0','right':'a==255'})
    assert '(bvadd v0 (_ bv1 8))' in smt and smt.count('(check-sat)')==5
    assert classify(['sat','unsat','sat','unsat','unsat'])=='equivalent_in_model'
    assert classify(['unsat']*5)=='inconsistent_assumptions'
    assert classify(['sat','unknown','unknown','unknown','unknown'])=='unknown'
    with pytest.raises(ValueError):make_script({'variables':{},'left':'__import__("os")','right':'True'})


def test_interprocedural_effects_and_cfg():
    nodes=[{'id':'s','name':'state','kind':'VariableDeclaration'},{'id':'a','name':'a','kind':'FunctionDefinition'},{'id':'b','name':'b','kind':'FunctionDefinition'}]
    edges=[{'source':'a','target':'b','kind':'call_reference'},{'source':'b','target':'s','kind':'write'},{'source':'b','target':None,'kind':'unknown_call'}]
    rows,deps,complete=enrich(nodes,edges);assert complete and rows[0]['may_writes']==['s'] and 'unknown_call' in rows[0]['unknown_effects']
    assert deps[0]['writers']==['a','b']
    body={'nodeType':'Block','statements':[{'nodeType':'IfStatement','id':1,'trueBody':{'nodeType':'Return','id':2},'falseBody':{'nodeType':'ExpressionStatement','id':3,'expression':{}}}]}
    ns,es,u=structural_cfg(body,'fn','x:',lambda n:{});assert {e['kind'] for e in es}>={'true','false','terminate'} and not u


def test_dependency_aware_lookahead_prefers_prerequisite():
    cfg=PolicyConfig(kind='bayesian',lookahead=2,cost_weight=0,prior=(1,1),objective='distinct_findings')
    a=InvestigationAction(operator='discover',target='setup',provider='A',domain='security',cost=Cost(calls=1),produces=('ready',))
    b=InvestigationAction(operator='verify',target='exp',provider='B',domain='security',cost=Cost(calls=1),prerequisites=('ready',))
    c=InvestigationAction(operator='refine',target='other',provider='C',domain='security',cost=Cost(calls=1))
    policy=BayesianPolicy(cfg)
    for i in range(10):policy.observe(b,Outcome(action_id=b.id,candidate=str(i),label='success',label_source='external_adjudication',cost=b.cost,reward=2))
    assert policy.choose([a,b,c],{'calls':2})[0].id==a.id

async def test_adjudication_and_opt_in_transfer(tmp_path):
    root,home,cfg=setup(tmp_path);cfg.policy=PolicyConfig(kind='bayesian',max_rollouts=1)
    s=new_session(home,'Fixture',cfg,root)
    try:
        await Engine(s).run();row=s.meta('v6/outcomes')[0];cid=row['outcome']['candidate'];assert row['outcome']['label']=='unknown'
        label=adjudicate(s,cid,'success','independent fixture judgement',dataset='train')
        assert effective_rows(s)[0]['outcome']['label']=='success' and label['dataset']=='train'
        registry=CalibrationRegistry(home);assert not registry.load('train',s.path.name,'different','general')
        assert not registry.load('train','other',baseline_identity(s),'general')
        loaded=registry.load('train','other','different','general');assert len(loaded)==1 and loaded[0]['outcome']['evidence']==[]
        assert calibration_report(s)['labelled_predictions']==1
    finally:s.close()

async def test_terminal_domain_policy_and_jobs_picker(tmp_path):
    from prompt_toolkit.input import create_pipe_input
    from aarsa.terminal import TerminalApp
    from test_terminal_v11 import Output, until, rendered
    root,home,cfg=setup(tmp_path)
    # This test exercises actual keyboard events, not just command parsing.
    with create_pipe_input() as inp:
        app=TerminalApp(home,root,cfg,input=inp,output=Output(30,100));task=asyncio.create_task(app.run_async())
        try:
            await until(lambda:app.app.is_running)
            inp.send_text('/domain\r');await until(lambda:app.modal=='picker')
            inp.send_text('Smart contract\r');await until(lambda:app.controller.config.cartridge=='security')
            inp.send_text('/policy\r');await until(lambda:app.modal=='picker')
            inp.send_text('Hybrid\r');await until(lambda:app.controller.config.policy.kind=='hybrid')
            inp.send_text('/domain general\r');await until(lambda:app.controller.config.cartridge=='general')
            inp.send_text('/agent Inspect this fixture\r');await until(lambda:app.controller.store is not None and 'Session ' in app.log.text and not app._live,15)
            # Read-model fixture: historical job records are durable; the UI
            # should display the actual rows, support filtering and refresh.
            from aarsa.store import Store
            path=app.controller.store.path
            s=Store(path)
            try:s.set_meta('v61/jobs/fixture',[{'id':'local-job','kind':'command','status':'finished','exit_code':0,'started':1}])
            finally:s.close()
            inp.send_text('/jobs\r');await until(lambda:app.modal=='picker' and app.picker.get('inspector')=='jobs')
            inp.send_text('local-job');await until(lambda:bool(app.picker_matches()))
            assert app.picker_matches()[0][0]=='local-job'
            await app.refresh_job_picker();assert app.picker['search'].text=='local-job' and app.picker_matches()[0][0]=='local-job'
            inp.send_text('\r');await until(lambda:app.modal=='inspect')
            assert 'Window too small' not in rendered(app)
            inp.send_text('\x1b');await until(lambda:app.modal is None)
            inp.send_text('\x11');await task
        finally:
            if not task.done():app.app.exit();await task
