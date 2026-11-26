"""V7 acceptance tests. Local executables and demo providers are fixtures."""
import json
import pytest
from aarsa.config import PolicyConfig
from aarsa.contextual_policy import ContextualPolicy, Proposal, remaining_projection, charge_cost
from aarsa.metareasoning import Cost, InvestigationAction, Outcome
from aarsa.investigation_v7 import empty_ledger, measure, frontier, behavior_archive
from aarsa.engine import Engine, new_session
from aarsa.providers import DemoProvider, Completion
from aarsa.schema import Candidate, Result
from aarsa.security_benchmark import grade_security, metrics, validate_assessments
from aarsa.experiments import campaign
from aarsa.campaign_lifecycle import result_details, classify_details
from aarsa.session import inspect
from test_v6 import fixture
from test_v61 import runner_fixture, open_runner


def proposal(target, context, *, operator='discover', dependency=None, unlock=None, importance=1., provider='fixture'):
    a=InvestigationAction(operator=operator,target=target,provider=provider,domain='security',cost=Cost(calls=1,tokens=10),niche=target,prerequisites=(dependency,) if dependency else (),produces_on_success=(unlock,) if unlock else ())
    return Proposal(a,tuple(context),dependency,unlock,importance)


def feedback(p, candidate, score):
    return {'action':p.action.model_dump(),'context':list(p.context),'progress':{'score':score},'outcome':Outcome(action_id=p.id,candidate=candidate,cost=p.action.cost).model_dump()}


def test_contextual_progress_learns_without_correctness_labels():
    a=proposal('property A',['source','unseen']);b=proposal('property B',['source','observed']);cold=proposal('other',['other'],provider='new')
    history=[feedback(a,'a'+str(i),.8) for i in range(30)]+[feedback(b,'b'+str(i),0.) for i in range(30)]
    p=ContextualPolicy(PolicyConfig(kind='contextual'),13,history+history)
    aa,ab=p.posterior(a);ba,bb=p.posterior(b)
    assert aa/(aa+ab)>.65 and ba/(ba+bb)<.2
    assert p.posterior(cold)==(1,1) and not p.labels
    picked,detail=p.choose([a,b,cold],{'calls':2,'tokens':100},sequence=1)
    assert picked and detail['reason']=='contextual_contingent_selection'
    assert len(p.seen)==60


def test_contingent_action_is_planned_but_not_dispatched_early():
    a=proposal('read source',['source'],unlock='fact',importance=.3)
    b=proposal('derive property',['property'],operator='refine',dependency='fact',importance=50.)
    c=proposal('unrelated',['source'],importance=.4)
    p=ContextualPolicy(PolicyConfig(kind='contextual',lookahead=2,cost_weight=0),4)
    picked,detail=p.choose([a,b,c],{'calls':2,'tokens':100},sequence=1)
    assert picked.id==a.id and detail['contingent_nodes']==1
    picked,_=p.choose([a,b,c],{'calls':1,'tokens':100},sequence=1,available=['fact'])
    assert picked.id==b.id
    picked,_=p.choose([b],{'calls':2,'tokens':100},sequence=1)
    assert picked is None


def test_projection_reconciles_charges():
    head={'calls':5,'tokens':400,'dollars':None,'seconds':30}
    estimated=Cost(calls=4,tokens=300,seconds=10)
    charged=Cost(calls=2,tokens=200)
    assert remaining_projection(head,[(estimated,charged)])=={'calls':3,'tokens':300,'dollars':None,'seconds':30}
    assert remaining_projection(head,[(estimated,Cost(calls=5,tokens=800))])==head


def test_marginal_progress_deduplicates_overlapping_source_ranges():
    ledger=empty_ledger()
    o={'spans':{'Counter.sol':[[1,5]]},'records':{},'experiments':{},'oracle':False,'evidence':['e1']}
    assert measure(o,ledger)['new_lines']==5
    assert measure(o,ledger)['score']==0
    assert measure(o|{'spans':{'Counter.sol':[[3,7]]}},ledger)['new_lines']==2


class SourceFixtureProvider(DemoProvider):
    async def complete(self, system, prompt, max_tokens, timeout):
        obj=json.loads(prompt)
        if obj.get('role')=='worker':
            if not obj.get('observations'):
                v={'actions':[{'name':'read','args':{'path':'Counter.sol'}}],'done':False}
            else:
                v={'answer':'Fixture source inspection only.','open_questions':['What is the specified transition?'],'done':True}
            return Completion(json.dumps(v),max(1,len(prompt)//4),40)
        return await super().complete(system,prompt,max_tokens,timeout)


async def test_real_frontier_and_contextual_engine(tmp_path):
    root,home,cfg=fixture(tmp_path);cfg.cartridge='security';cfg.policy=PolicyConfig(kind='contextual',max_rollouts=3,lookahead=2);cfg.budget.concurrency=1
    s=new_session(home,'Examine local Counter fixture',cfg,root)
    try:
        provider=SourceFixtureProvider(cfg.provider)
        actions=frontier(s,cfg,[],{},[provider],{},empty_ledger(),{}, {},1)
        assert any(p.unlock for p in actions) and any(p.dependency for p in actions)
        result=await Engine(s,provider_factory=lambda p,r:SourceFixtureProvider(p)).run()
        progress=s.meta('v7/progress',[])
        assert len(progress)==3 and len(s.candidates())==3
        assert progress[0]['progress']['new_lines']>0,progress
        assert all(row['outcome']['label']=='unknown' for row in progress)
        assert all(not row['progress']['is_correctness_label'] for row in progress)
        assert s.meta('v7/gates') and not s.meta('v7/pending')
        assert any(s.meta('v6/archive').values())
        assert result.usage['calls']<=cfg.budget.calls
        assert inspect(s,'compute')['policy']['kind']=='contextual'
    finally:s.close()


async def test_campaign_configuration_applied_and_replayed(tmp_path):
    root,home,cfg=runner_fixture(tmp_path,('forge',));bin=tmp_path/'bin';bin.mkdir();exe=bin/'forge'
    exe.write_text('''#!/usr/bin/env python3
import os,sys,json
if '--version' in sys.argv: print('fixture forge')
else:
 print(json.dumps({'suite':{'test_results':{'testCounter()':{'status':'Success','kind':{'argv':sys.argv[1:],'depth':os.getenv('FOUNDRY_INVARIANT_DEPTH'),'runs':os.getenv('FOUNDRY_INVARIANT_RUNS')}}}}}))
''');exe.chmod(0o755);cfg.tools.tool_dirs=[str(bin)]
    s,r=open_runner(root,home,cfg)
    try:
        p=await campaign(r,{'op':'prepare','tool':'foundry','target':'Counter.sol','runs':73,'sequence_length':19,'workers':4,'seed':10})
        assert p['effective_configuration']['invariant_depth']==19
        row=await campaign(r,{'op':'run_plan','id':p['id']})
        assert row['status']=='tests_passed_observed',row
        raw=json.loads(s.get(s.evidence(row['command']).artifact));kind=json.loads(raw['stdout'])['suite']['test_results']['testCounter()']['kind']
        assert kind['depth']=='19' and kind['runs']=='73' and '--threads' in kind['argv'] and kind['argv'][kind['argv'].index('--threads')+1]=='4'
        replay=await campaign(r,{'op':'replay','id':row['id']})
        assert replay['status']==row['status']
        assert replay['environment']==row['environment']
    finally:await r.runtime.close();s.close()


def test_tool_specific_observations(tmp_path):
    root,home,cfg=runner_fixture(tmp_path);s,r=open_runner(root,home,cfg)
    try:
        payload={'test_results':{'Fixture':[{'name':'checkCounter','exitcode':1,'models':[{'x':1}]}]}}
        raw=json.dumps(payload).encode();sha=s.put(raw)
        record={'stdout':'','stderr':'','exit_code':1}
        d=result_details('halmos',record,{'lab/halmos.json':{'sha':sha,'bytes':len(raw)}},s,r.root)
        assert d['tests'][0]['status']=='counterexample'
        assert classify_details('halmos','nonzero_uninterpreted',d,record)=='counterexample_candidate'
        record={'stdout':'[FAILED] Property test: example','stderr':'','exit_code':1}
        d=result_details('medusa',record,{},s,r.root)
        assert classify_details('medusa','nonzero_uninterpreted',d,record)=='counterexample_candidate'
    finally:s.close()


async def test_multi_candidate_withheld_security_grader(tmp_path):
    root,home,cfg=runner_fixture(tmp_path,('python3',));s=new_session(home,'Local fixture',cfg,root)
    try:
        for i in range(3):s.save_candidate(Candidate(id=f'c{i}',generation=i+1,slot=0,parents=[],blind=True,status='complete',answer='fixture'))
        ds=[{'id':str(i),'claim':claim,'candidates':[f'c{i}'],'evidence':[]} for i,claim in enumerate(['A','B','A'])]
        result=Result(session=s.path.name,task='fixture',stop_reason='complete',answer='',discoveries=ds)
        oracle=tmp_path/'oracle';oracle.mkdir();(oracle/'grade.py').write_text('''import json,sys
x=json.load(open(sys.argv[1]));print(json.dumps({'assessments':[{'claim_id':c['claim_id'],'verdict':'accepted','root_cause':c['claim']} for c in x['claims']]}))
''')
        graded=await grade_security(s,cfg,result,oracle,['python3','{grader}/grade.py','{findings}'],['A','B'])
        assert graded['pass'],graded
        assert graded['security']['root_cause_recall']==1 and graded['security']['duplicate_accepted_claims']==1
        assert len(graded['grader_runs'])==3
        assert not (root/'__aarsa_findings.json').exists()
        with pytest.raises(ValueError):validate_assessments({'assessments':[]},{'F-x'},{'A'})
    finally:s.close()
