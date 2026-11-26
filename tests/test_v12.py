"""V12 correctness regressions on synthetic/local fixtures only."""
import json
import os
import shutil
import subprocess
from collections import Counter
from types import SimpleNamespace

import pytest

from aarsa.budget import Budget
from aarsa.cartridges import load_cartridge
from aarsa.config import Config
from aarsa.deep_security import analyze as deep
from aarsa.exploit_synthesis import _compatible, seed_population, synthesize
from aarsa.interprocedural_dataflow import analyze as flow
from aarsa.investigation_v7 import empty_ledger, frontier
from aarsa.schema import Candidate
from aarsa.security_graph import build, query
from aarsa.security_observations import classify, generated_witness, same_witness, TEST_NAME
from aarsa.security_scale import _execution_frontier, _harness, _record_feedback, _feedback, _pinned_args, feedback_key, tool
from aarsa.session import inspect
from aarsa.terminal import semantics_summary
from aarsa.tools import ToolRunner
from aarsa.workspace import Workspace
from test_v9 import security_session, build_info
from test_v11 import n, params, locate


def candidate():
    return seed_population({'semantic_obligations':[{'id':'o','kind':'derived_state_consistency','target':'f','priority':4,'evidence':{}}]})[0]


def steps():
    return {'positive':[{'target':'0xAAbbccDDeeFF00112233445566778899AAbbCCdd','actor':'0x1234567890ABCDEF1234567890abcdef12345678','calldata':'0x'}],
            'negative':[{'target':'0xAAbbccDDeeFF00112233445566778899AAbbCCdd','actor':'0x1234567890ABCDEF1234567890abcdef12345678','calldata':'0x'}]}


def test_address_literals_are_explicit_typed_bytes_for_all_positions():
    args=steps() | {'token':'0xabcdefabcdefabcdefabcdefabcdefabcdefabcd'}
    _,src=_harness(candidate(),args)
    assert 'address(bytes20(hex"aabbccddeeff00112233445566778899aabbccdd"))' in src
    assert 'address(bytes20(hex"1234567890abcdef1234567890abcdef12345678"))' in src
    assert 'address(bytes20(hex"abcdefabcdefabcdefabcdefabcdefabcdefabcd"))' in src
    assert '0xaabbccddeeff' not in src
    assert src.index('test isolation failed') < src.index('candidate creates excess realizable value')


def test_pinned_measurement_defaults_do_not_change_when_prefix_is_removed():
    args=steps();args['positive'].append(dict(args['positive'][0],target='0x'+'9'*40,actor='0x'+'8'*40))
    pinned=_pinned_args(args)
    reduced=_pinned_args(pinned | {'positive':pinned['positive'][1:]})
    assert reduced['measure_actor']==args['positive'][0]['actor']
    assert reduced['measure_target']==args['positive'][-1]['target']


@pytest.mark.parametrize('status,tests,expected',[
    ('property_results_observed',[{'status':'passed'}],'partial_pass_observed'),
    ('counterexample_candidate',[{'status':'Failure'}],'unbound_failure'),
    ('tests_passed_observed',[{'status':'Success'}],'bounded_negative'),
    ('tool_test_error',[],'invalid_or_incomplete'),
    ('solver_sat',[],'other_observation'),
])
def test_outcome_is_not_a_correctness_or_reachability_label(status,tests,expected):
    row=classify({'status':status,'details':{'complete_output':True,'tests':tests},'state_after':'hash','stdout':'different'})
    assert row['outcome']==expected and row['state_fingerprint'] is None
    assert row['causal_support']=='unadjudicated' and not row['independent_replay']


def test_failed_setup_and_output_changes_never_promote_or_erase_candidate():
    c=candidate();g={'revision':'r','exploit_candidates':[c]}
    base={'candidate':c['id'],'graph_revision':'r'}
    observations=[base|{'outcome':'partial_pass_observed','state_fingerprint':'x'},base|{'outcome':'partial_pass_observed','state_fingerprint':'y'},base|{'outcome':'invalid_or_incomplete'},base|{'outcome':'unbound_failure'}]
    row=_execution_frontier(g,observations)[0]
    assert row['id']==c['id'] and row['pareto']==c['pareto']
    assert row['execution_feedback']['state_regions']==0
    assert row['execution_feedback']['distinct_outcomes']=={'partial_pass_observed':1,'invalid_or_incomplete':1,'unbound_failure':1}
    assert row['review_status']=='review_required'


def result(reason,artifact='a'*64,contract='Aarsa_fixture'):
    return {'tool':'foundry','status':'counterexample_candidate','details':{'complete_output':True,
      'tests':[{'suite':'test/Fixture.t.sol:'+contract,'name':TEST_NAME,'status':'Failure','reason':reason}],
      'counterexamples':[{'name':TEST_NAME,'artifact':artifact,'format':'foundry-json'}] if artifact else []}}


def test_exact_property_and_native_witness_minimization_gate():
    original=generated_witness(result('candidate creates excess realizable value: 2 > 1'),'Aarsa_fixture','p')
    assert original and same_witness(original,original)
    for reason in ('candidate call reverted','test isolation failed','candidate diverges from causal control state','candidate creates excess realizable value: 3 > 1'):
        trial=generated_witness(result(reason),'Aarsa_fixture','p')
        assert not same_witness(original,trial)
    assert not same_witness(original,generated_witness(result(original['reason'],'b'*64),'Aarsa_fixture','p'))
    assert not same_witness(original,generated_witness(result(original['reason']),'Aarsa_fixture','different-property'))
    no_artifact=generated_witness(result(original['reason'],None),'Aarsa_fixture','p')
    assert no_artifact and not same_witness(no_artifact,no_artifact)
    assert generated_witness(result(original['reason'],contract='Other'),'Aarsa_fixture','p') is None


@pytest.mark.parametrize('k',[1,2,4])
def test_exact_parent_count_and_resolved_genealogy(k):
    graph={'dataflow_paths':[{'function':'f','source':'p'+str(i),'source_kind':'external_parameter','sink':'w','sink_kind':'state_write','edges':[]} for i in range(3)]}
    plan=synthesize(graph,width=12,parents=k,rounds=2,seed=3)
    inv={r['id']:r for r in plan['population']+plan['reserve']}
    assert len(inv)==plan['inventory_count']
    for child in plan['generated_children']:
        assert len(child['parents'])==k==len(set(child['parents']))
        assert child['parents']==[r['id'] for r in child['evidence']['parent_evidence']]
        assert all(p in inv for p in child['parents'])
    if k in (1,2,4):
        assert plan['generated_children']
    assert synthesize(graph,width=12,parents=k,rounds=2,seed=3)==plan


def test_no_unadjudicated_cross_target_or_cross_mechanism_composition():
    left=candidate();right=left|{'id':'r','target':'unrelated'}
    assert not _compatible(left,right)[0]
    assert not _compatible(left,left|{'id':'r','family':'different'})[0]
    assert _compatible(left,left|{'id':'r'})[0]


def test_reserve_preserves_families_even_when_width_is_two():
    graph={'semantic_obligations':[{'id':str(i),'kind':kind,'target':str(i),'priority':4,'evidence':{}} for i,kind in enumerate(['derived_state_consistency','repeated_precision_amplification','incomplete_input_binding','repeatable_state_cycle','roundtrip_value_nonincrease'])]}
    plan=synthesize(graph,width=2,parents=2,rounds=2)
    assert len(plan['population'])==2
    assert len({r['family'] for r in plan['population']+plan['reserve']})==5
    assert len({r['id'] for r in plan['population']+plan['reserve']})==plan['inventory_count']


def mutation_ast():
    stored=n('VariableDeclaration',2,name='stored',stateVariable=True,typeDescriptions={'typeString':'uint256'})
    mapping=n('VariableDeclaration',3,name='balances',stateVariable=True,typeDescriptions={'typeString':'mapping(uint256 => uint256)'})
    key=n('VariableDeclaration',4,name='key',typeDescriptions={'typeString':'uint256'})
    amount=n('VariableDeclaration',5,name='amount',typeDescriptions={'typeString':'uint256'})
    den=n('VariableDeclaration',6,name='denominator',typeDescriptions={'typeString':'uint256'})
    inc=n('UnaryOperation',10,operator='++',subExpression=n('Identifier',11,referencedDeclaration=2))
    delete=n('UnaryOperation',12,operator='delete',subExpression=n('IndexAccess',13,baseExpression=n('Identifier',14,referencedDeclaration=3),indexExpression=n('Identifier',15,referencedDeclaration=4)))
    compound=n('Assignment',16,operator='+=',leftHandSide=n('Identifier',17,referencedDeclaration=2),rightHandSide=n('Identifier',18,referencedDeclaration=5))
    div=n('BinaryOperation',19,operator='/',leftExpression=n('Identifier',20,referencedDeclaration=5),rightExpression=n('Identifier',21,referencedDeclaration=6),typeDescriptions={'typeString':'uint256'})
    assign=n('Assignment',22,operator='=',leftHandSide=n('Identifier',23,referencedDeclaration=2),rightHandSide=div)
    fun=n('FunctionDefinition',30,name='mutate',visibility='external',kind='function',parameters=params(31,[key,amount,den]),returnParameters=params(32,[]),modifiers=[],body=n('Block',33,statements=[n('ExpressionStatement',i+40,expression=x) for i,x in enumerate([inc,delete,compound,assign])]))
    return n('SourceUnit',1,nodes=[n('ContractDefinition',50,name='Fixture',contractKind='contract',nodes=[stored,mapping,fun])])


def check_mutations(ast):
    model=flow([(ast,locate)],'u:')
    writes=[r for r in model['nodes'] if r.get('sink_kind')=='state_write']
    assert {r['operator'] for r in writes}>={'++','delete','+=','='}
    deletion=next(r for r in writes if r['operator']=='delete')
    assert deletion['reset'] and any(e['target']==deletion['id'] and e['kind']=='write_index' for e in model['edges'])
    assert model['language_coverage']=='partial' and 'converged_within_bounds' in model
    numeric=deep([(ast,locate)],{},'u:')
    assert any(r.get('operation')=='native_integer_division' for r in numeric['rounding_operations'])


def test_mutations_and_native_division():
    check_mutations(mutation_ast())


@pytest.mark.asyncio
async def test_current_graph_revision_routes_consistently_and_isolated(tmp_path):
    root,cfg,store=security_session(tmp_path)
    try:
        store.set_meta('generated_inputs',{'artifacts':{}})
        actual=Config.model_validate(store.info()['config']);ws=Workspace(store,actual.tools)
        first=store.path/'first';second=store.path/'second';ws.checkout(first);ws.checkout(second)
        sub=first/'out/build-info';sub.mkdir(parents=True);(sub/'fixture.json').write_text(json.dumps(build_info()))
        r=SimpleNamespace(store=store,workspace=ws,root=first,cfg=actual.tools,worker='first',allowed=set())
        sibling=SimpleNamespace(store=store,workspace=ws,root=second,cfg=actual.tools,worker='second',allowed=set())
        current=await query(r,{'current':True,'op':'overview'})
        assert current['exploit_candidates']>0
        selected=await tool(r,{'current':True,'graph_revision':current['graph_revision'],'op':'plan'})
        assert selected['total']==current['exploit_candidates']
        with pytest.raises(ValueError,match='revision mismatch'):
            await tool(sibling,{'current':True,'graph_revision':current['graph_revision'],'op':'plan'})
        assert (await tool(sibling,{'current':True,'op':'plan'}))['total']==0
    finally:store.close()


@pytest.mark.asyncio
async def test_feedback_provenance_scheduler_and_terminal_read_model(tmp_path):
    root,cfg,store=security_session(tmp_path)
    actual=Config.model_validate(store.info()['config'])
    # Mock executable, real process/campaign parser and captured bytes.
    bin_dir=tmp_path/'bin';bin_dir.mkdir()
    executable=bin_dir/'medusa';executable.write_text('#!/bin/sh\nif [ "$1" = "--version" ]; then echo fixture; else echo "[PASSED] Property test: fixture"; fi\n');executable.chmod(0o755)
    actual.tools.tool_dirs=[str(bin_dir)];actual.tools.allowed_commands=['medusa']
    ws=Workspace(store,actual.tools)
    checkout=store.path/'first';ws.checkout(checkout)
    r=ToolRunner(store,ws,checkout,'first',Budget(store,cfg.budget),domain_tools=load_cartridge('security').tools)
    try:
        from aarsa.experiments import campaign as execute_campaign
        graph=build(r);c=graph['exploit_candidates'][0]
        campaign=await execute_campaign(r,{'tool':'medusa','arguments':[]})
        evidence=store.evidence(campaign['command'])
        assert campaign['status']=='property_results_observed'
        row=_record_feedback(r,graph,c['id'],campaign)
        with pytest.raises(ValueError,match='classification'):
            _record_feedback(r,graph,c['id'],campaign|{'status':'counterexample_candidate'})
        assert row['outcome']=='partial_pass_observed' and row['state_fingerprint'] is None
        assert len(_feedback(r,graph))==1
        _record_feedback(r,graph,c['id'],campaign);assert len(_feedback(r,graph))==1
        sibling=SimpleNamespace(store=store,worker='other')
        assert _feedback(sibling,graph)==[]
        with pytest.raises(PermissionError):
            _record_feedback(SimpleNamespace(store=store,worker='other',allowed=set()),graph,c['id'],campaign)
        parent=Candidate(id='first',generation=1,slot=0,parents=[],blind=True,status='complete',evidence=[evidence.id])
        provider=SimpleNamespace(config=cfg.provider)
        proposals=frontier(store,cfg,[parent],{},[provider],{},empty_ledger(),{},Counter(),1)
        assert any(p.context==('security_review','partial_pass_observed') for p in proposals)
        proposals=frontier(store,cfg,[parent.model_copy(update={'evidence':[]})],{},[provider],{},empty_ledger(),{},Counter(),1)
        assert not any(p.context and p.context[0]=='security_review' for p in proposals)
        view=inspect(store,'semantics');assert view['execution_review']['outcomes']=={'partial_pass_observed':1}
        assert 'Semantic EVM state coverage: unmeasured' in semantics_summary(view)
    finally:await r.runtime.close();store.close()


def compile_solc(sources,output):
    exe=shutil.which('solc')
    if not exe:
        if os.getenv('AARSA_REQUIRE_SOLC')=='1':pytest.fail('required solc unavailable')
        pytest.skip('real solc not installed')
    standard={'language':'Solidity','sources':{name:{'content':text} for name,text in sources.items()},'settings':{'outputSelection':output}}
    proc=subprocess.run([exe,'--standard-json'],input=json.dumps(standard),text=True,capture_output=True,timeout=30,check=True)
    data=json.loads(proc.stdout)
    assert not [e for e in data.get('errors',[]) if e.get('severity')=='error'],data.get('errors')
    return data


def test_real_solc_generated_address_harness():
    # Minimal interface stub for isolated compiler syntax checks only; no claim
    # of actual Foundry runtime behavior or chain execution.
    stub='''pragma solidity ^0.8.19;
interface Vm { function deal(address,uint256) external; function startPrank(address) external; function stopPrank() external; function snapshot() external returns(uint256); function revertTo(uint256) external returns(bool); }
contract Test { Vm internal vm; function assertLe(int256,int256,string memory) internal pure {} function assertEq(bytes32,bytes32,string memory) internal pure {} }
'''
    _,src=_harness(candidate(),steps()|{'token':'0xabcdefabcdefabcdefabcdefabcdefabcdefabcd'})
    compile_solc({'Fixture.t.sol':src,'forge-std/Test.sol':stub},{'*':{'*':['abi','evm.bytecode.object']}})


def test_real_solc_mutation_ast():
    source='''pragma solidity ^0.8.19; contract Fixture { uint256 stored; mapping(uint256=>uint256) balances; function mutate(uint256 key,uint256 amount,uint256 denominator) external { stored++; delete balances[key]; stored += amount; stored = amount / denominator; } }'''
    output=compile_solc({'Fixture.sol':source},{'*':{'':['ast']}})
    check_mutations(output['sources']['Fixture.sol']['ast'])


@pytest.mark.asyncio
async def test_controller_refuses_different_witness_and_validates_cap_before_execution(tmp_path,monkeypatch):
    import aarsa.security_scale as scale
    root,cfg,store=security_session(tmp_path)
    try:
        adapter=SimpleNamespace(store=store,workspace=SimpleNamespace(baseline=lambda:store.meta('baseline')),worker='fixture')
        graph=build(adapter);candidate_id=graph['exploit_candidates'][0]['id']
        args=steps();args['positive'].append(dict(args['positive'][0]))
        calls=[]
        original={'property':'p','comparison':'value_comparison','reason':'candidate creates excess realizable value: 2 > 1','counterexample_artifact':'a'*64}
        async def mock_run(r,g,c,a):
            calls.append(a)
            return {'campaign':{'status':'counterexample_candidate'},'feedback':{'witness':original if len(calls)==1 else None}}
        monkeypatch.setattr(scale,'_run_harness',mock_run)
        with pytest.raises(ValueError,match='minimize_runs'):
            await scale.tool(adapter,args|{'op':'execute','candidate':candidate_id,'minimize_runs':-1})
        assert not calls
        result=await scale.tool(adapter,args|{'op':'execute','candidate':candidate_id,'minimize_runs':1})
        assert result['attempts']==2 and result['minimized_positive']==args['positive']
        assert result['accepted']==result['baseline']
    finally:store.close()


def test_width_smaller_than_parent_count_does_not_invent_parents():
    graph={'dataflow_paths':[{'function':'f','source':'p','source_kind':'external_parameter','sink':'w','sink_kind':'state_write','edges':[]}]}
    plan=synthesize(graph,width=2,parents=4,rounds=3)
    assert plan['configured_parents']==4 and not plan['generated_children']
    assert len(plan['population'])<=2
