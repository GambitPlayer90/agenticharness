from __future__ import annotations
import json, os, subprocess, sys
from pathlib import Path
import pytest
from aarsa.config import Config,ProviderConfig,RSAConfig,BudgetConfig
from aarsa.benchmark import benchmark, strategy
from aarsa.engine import new_session,Engine
from aarsa.session import SessionController
from aarsa.chat import command

@pytest.mark.asyncio
async def test_hidden_grading_and_ablation(tmp_path):
    work=tmp_path/'work'; work.mkdir(); (work/'value.txt').write_text('correct')
    grader=tmp_path/'grader'; grader.mkdir(); (grader/'secret_check.py').write_text('from pathlib import Path\nimport sys\nassert (Path(sys.argv[1])/"value.txt").read_text()=="correct"\n')
    m=tmp_path/'benchmark.json'; m.write_text(json.dumps({'tasks':[{'id':'fixture','workspace':'work','prompt':'inspect','grader':{'directory':'grader','argv':['python3','{grader}/secret_check.py','{workspace}']}}]}))
    cfg=Config(provider=ProviderConfig(kind='demo'),rsa=RSAConfig(population=2,parents=1,blind=0,generations=2,min_generations=1,max_population=2),budget=BudgetConfig(calls=30,tokens=300000,seconds=20,output_tokens=512)); cfg.tools.execution='trusted'; cfg.tools.allowed_commands=['python3']
    report=await benchmark(m,tmp_path/'home',cfg,['direct','no_review']); assert all(r['pass'] for r in report['rows']); assert report['summary']['direct']['passes']==1
    from aarsa.engine import open_session
    for row in report['rows']:
        s=open_session(tmp_path/'home',row['session'])
        try:
            assert 'secret_check.py' not in s.meta('baseline')
            # Hidden grader has no worker-side prompt or evidence reference.
            assert all(e.worker!='hidden-grader' for c in s.candidates() for e in (s.evidence(id) for id in c.evidence))
        finally:s.close()
    assert not strategy(cfg,'no_archive').rsa.archive
    assert not strategy(cfg,'fixed_compute').rsa.adaptive

@pytest.mark.asyncio
async def test_chat_session_and_commands(tmp_path):
    root=tmp_path/'root'; root.mkdir(); cfg=Config(provider=ProviderConfig(kind='demo')); c=SessionController(tmp_path/'home',root,cfg)
    assert 'Mode: direct'==await command(c,'/mode direct')
    t=c.start('first'); r=await t; c.remember(r); assert len(c.history)==2
    t=c.start('second'); r=await t; assert r.selected; assert len(c.store.meta('history'))==2
    assert 'input_tokens' in await command(c,'/stats')
    assert 'execution' in await command(c,'/permissions')
    c.close()

def test_cli_end_to_end(tmp_path):
    root=tmp_path/'root'; root.mkdir(); (root/'hello.txt').write_text('hello'); home=tmp_path/'home'
    env=dict(os.environ); env['PYTHONPATH']=str(Path(__file__).resolve().parents[1]/'src')
    args=[sys.executable,'-m','aarsa','--home',str(home),'--workspace',str(root),'--demo']
    run=subprocess.run([*args,'run','inspect','--mode','direct','--output-format','json'],capture_output=True,text=True,env=env,timeout=20)
    assert run.returncode==0,run.stderr; r=json.loads(run.stdout); assert r['selected'] and r['generations']==1
    response=subprocess.run([*args,'inspect',r['session'],'genealogy'],capture_output=True,text=True,env=env,timeout=10); assert response.returncode==0; assert len(json.loads(response.stdout))==1
