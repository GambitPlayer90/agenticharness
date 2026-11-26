"""V6 local acceptance fixtures. Fake tool binaries are explicit fixtures, not EVM tests."""
from __future__ import annotations
import json
from pathlib import Path
import pytest
from aarsa.config import Config, ProviderConfig, BudgetConfig, PolicyConfig, with_mode
from aarsa.engine import Engine,new_session
from aarsa.metareasoning import BayesianPolicy, InvestigationAction, Cost, Outcome
from aarsa.semantic_archive import structural_id,relation
from aarsa.experiments import campaign,interpret
from aarsa.security_graph import analyze_unit
from aarsa.workspace import Workspace
from aarsa.budget import Budget
from aarsa.tools import ToolRunner
from aarsa.cartridges import load_cartridge
from aarsa.session import inspect
from aarsa.schema import Action
from aarsa.cli import parser,config_from
from aarsa.benchmark import strategy
from aarsa.store import digest


def fixture(tmp_path):
    root=tmp_path/'project';root.mkdir();(root/'Counter.sol').write_text('contract Counter { uint256 n; function increment() external { n += 1; } }\n')
    cfg=with_mode(Config(provider=ProviderConfig(kind='demo',model='v6-test'),budget=BudgetConfig(calls=40,tokens=300000,seconds=25,output_tokens=1024,concurrency=2)), 'adaptive')
    cfg.scouts=False;cfg.interventions=False;cfg.context.initial_tokens=4096;cfg.context.max_tokens=16000;cfg.context.max_turns=3
    cfg.rsa.population=3;cfg.rsa.parents=2;cfg.rsa.blind=1;cfg.rsa.generations=2;cfg.rsa.max_population=3
    cfg.verify.enabled=False;cfg.selection.comparative=False;cfg.selection.synthesize=False
    return root,tmp_path/'state',cfg


def test_policy_unknown_is_not_positive_and_duplicate_is_ignored():
    a=InvestigationAction(operator='discover',target='one',provider='A',domain='general',cost=Cost(calls=1,tokens=100))
    b=a.model_copy(update={'provider':'B'})
    p=BayesianPolicy(PolicyConfig(kind='bayesian',lookahead=2,cost_weight=0))
    p.observe(a,Outcome(action_id=a.id,candidate='c',label='success',label_source='unlabelled',cost=a.cost))
    assert p.distribution(a)==(1,1)
    o=Outcome(action_id=a.id,candidate='d',label='success',label_source='external_adjudication',cost=a.cost)
    p.observe(a,o);p.observe(a,o)
    assert p.distribution(a)==(2,1)
    choice,detail=p.choose([a,b],{'calls':1,'tokens':500,'dollars':None,'seconds':10})
    assert choice.id==a.id and detail['reason']=='bounded_bayesian_selection'
    assert p.choose([a,b],{'calls':0,'tokens':500})[0] is None
    assert p.choose([a,b],{'calls':1,'tokens':500},excluded=[a.id])[0].id==b.id


def test_semantic_identity_preserves_operators_and_case():
    assert structural_id('x > y') != structural_id('x < y')
    assert structural_id('x + 1') == structural_id('x+1')
    assert relation('x>y','x<y') == 'unknown'
    assert structural_id('X') != structural_id('x')


def test_cli_local_tools_and_baseline_policy():
    args=parser().parse_args(['--domain','smart_contract_security','--local-tools','--policy','hybrid','doctor'])
    cfg=config_from(args)
    assert cfg.cartridge=='security' and cfg.policy.kind=='hybrid'
    assert cfg.tools.execution=='trusted'
    assert {'forge','medusa','echidna','halmos','bash'}<=set(cfg.tools.allowed_commands)
    assert strategy(cfg,'rsa').policy.kind=='classic'
    assert strategy(cfg,'bayesian').policy.kind=='bayesian'
    assert Config(domain='security').cartridge=='security'


@pytest.mark.parametrize('kind',['bayesian','hybrid'])
async def test_continuous_scheduler_end_to_end(tmp_path,kind):
    root,home,cfg=fixture(tmp_path);cfg.policy=PolicyConfig(kind=kind,max_rollouts=3,lookahead=2)
    s=new_session(home,'Review this fixture',cfg,root)
    try:
        result=await Engine(s).run()
        rows=s.meta('v6/outcomes',[])
        assert len(rows)==3
        assert len(s.candidates())==3
        assert len({x['outcome']['candidate'] for x in rows})==3
        assert all(x['outcome']['label']=='unknown' for x in rows)
        assert all(x['outcome']['cost']['calls']>0 for x in rows)
        assert result.diagnostics['metareasoning']['policy']==kind
        assert inspect(s,'compute')['policy']['kind']==kind
        assert result.usage['calls']<=cfg.budget.calls
    finally:s.close()


def test_tool_classification():
    record={'stdout':'{}','stderr':'','exit_code':0}
    assert interpret('foundry',record)=='no_test_results'
    record['stdout']=json.dumps({'suite':{'test_results':{'testX()':{'status':'Success'}}}})
    assert interpret('foundry',record)=='tests_passed_observed'
    assert interpret('foundry',record|{'timed_out':True})=='timeout'
    assert interpret('medusa',record)=='completed_uninterpreted'
    assert interpret('z3',record|{'stdout':'unsat\n'})=='solver_unsat'


async def test_managed_experiment_actual_subprocess_and_replay(tmp_path):
    root,home,cfg=fixture(tmp_path);cfg.cartridge='security';cfg.tools.execution='trusted';cfg.tools.allowed_commands=['forge']
    tools=tmp_path/'bin';tools.mkdir();fake=tools/'forge'
    fake.write_text('#!/usr/bin/env python3\nimport sys,json\nif "--version" in sys.argv: print("fixture forge 0")\nelse: print(json.dumps({"suite":{"test_results":{"testCounter()":{"status":"Success"}}}}))\n');fake.chmod(0o755)
    cfg.tools.tool_dirs=[str(tools)]
    s=new_session(home,'Local experiment fixture',cfg,root)
    try:
        actual=Config.model_validate(s.info()['config']);ws=Workspace(s,actual.tools);checkout=s.path/'fixture';ws.checkout(checkout)
        r=ToolRunner(s,ws,checkout,'test',Budget(s,cfg.budget),domain_tools=load_cartridge('security').tools)
        row=await campaign(r,{'tool':'foundry','arguments':[],'artifacts':[]})
        assert row['status']=='tests_passed_observed',row
        assert s.evidence(row['command']).kind=='command'
        assert row['version'] and row['state_before']==row['state_after']
        replay=await campaign(r,{'op':'replay','id':row['id']})
        assert replay['replay_of']==row['id'] and replay['status']==row['status']
        assert len(inspect(s,'jobs'))==2
        (checkout/'Counter.sol').write_text('changed')
        with pytest.raises(ValueError,match='production source changed'):await campaign(r,{'tool':'foundry'})
    finally:s.close()


def test_compiler_graph_reads_and_writes(tmp_path):
    root,home,cfg=fixture(tmp_path);s=new_session(home,'Graph fixture',cfg,root)
    try:
        name='Counter.sol';raw=(root/name).read_bytes();span=f'0:{len(raw)}:0'
        def node(typ,id,**kw):return dict(nodeType=typ,id=id,src=span,**kw)
        ast=node('SourceUnit',1,nodes=[node('ContractDefinition',2,name='Counter',nodes=[node('VariableDeclaration',3,name='n',stateVariable=True),node('FunctionDefinition',4,name='increment',body=node('Block',5,statements=[node('Assignment',6,operator='+=',leftHandSide=node('Identifier',7,referencedDeclaration=3),rightHandSide=node('Literal',8))]))])])
        data={'input':{'sources':{name:{'content':raw.decode()}}},'output':{'sources':{name:{'ast':ast}}}}
        g=analyze_unit(data,s.meta('baseline'),s,'fixture.json')
        assert len(g['nodes'])==3
        assert any(e['kind']=='read_write' and e['target'].endswith(':3') for e in g['edges'])
        data['input']['sources'][name]['content']='unmatched'
        assert not analyze_unit(data,s.meta('baseline'),s,'fixture.json')['nodes']
    finally:s.close()
