"""V13 trust-boundary, migration, reducer and control-plane regressions."""
from __future__ import annotations

import asyncio
import sqlite3
from types import SimpleNamespace

import pytest

from aarsa.approvals import authorize, list_requests, resolve_path
from aarsa.budget import Budget
from aarsa.cartridges import load_cartridge
from aarsa.config import BudgetConfig, Config, PolicyConfig, ProviderConfig
from aarsa.engine import new_session
from aarsa.evolution import result_discoveries
from aarsa.metareasoning import Cost, InvestigationAction
from aarsa.contextual_policy import Proposal
from aarsa.schema import Action, Candidate, Result
from aarsa.security import ledger
from aarsa.security.models import HypothesisProposal
from aarsa.security.replay import _require_pristine, create_bundle
from aarsa.store import Store, digest, dumps
from aarsa.tools import ToolRunner
from aarsa.ui_state import rows_for
from aarsa.workspace import Workspace
from aarsa.providers import Completion
from aarsa.verification import Verifier


SOURCE="""pragma solidity ^0.8.20;
contract Vault { uint256 public assets; function deposit() external payable { assets += msg.value; } }
"""


def fixture(tmp_path, *, approval="configured", policy="contextual_v9"):
    root=tmp_path/'project';root.mkdir(parents=True);(root/'Vault.sol').write_text(SOURCE);(root/'foundry.toml').write_text('[profile.default]\n')
    cfg=Config(cartridge='security',provider=ProviderConfig(kind='demo',model='v13-fixture'),
        budget=BudgetConfig(calls=40,tokens=400000,seconds=30,output_tokens=1024),policy=PolicyConfig(kind=policy))
    cfg.tools.approval_mode=approval;cfg.tools.execution='trusted';cfg.tools.allowed_commands=['python3'];cfg.verify.enabled=False
    store=new_session(tmp_path/'state','authorized fixture review',cfg,root)
    actual=Config.model_validate(store.info()['config']);workspace=Workspace(store,actual.tools)
    checkout=store.path/'worker';workspace.checkout(checkout)
    runner=ToolRunner(store,workspace,checkout,'worker',Budget(store,actual.budget),domain_tools=load_cartridge('security').tools)
    store.event('worker.started',worker='worker',parents=[],generation=0,slot=0,blind=False)
    return root,actual,store,workspace,runner


@pytest.mark.asyncio
async def test_model_cannot_self_promote_or_submit_observations(tmp_path):
    _,_,store,_,runner=fixture(tmp_path)
    try:
        source=await runner.action(Action(name='read',args={'path':'Vault.sol','start':1,'end':2}))
        payload={'operator':'cycle_value_conservation','property':'round trip cannot create assets',
            'expected_delta':'no positive asset delta','falsifier':'positive realizable delta','evidence':[source['id']],
            'status':'reportable','observations':[{'outcome':'success'}]}
        result=await runner.action(Action(name='security_research',args={'op':'hypothesis','hypothesis':payload}))
        assert 'error' in result and not ledger.all_records(store,kinds={'hypothesis'})
        legacy=await runner.action(Action(name='security_discovery',args={'op':'experiment','status':'validated'}))
        assert 'error' in legacy and not ledger.all_records(store,kinds={'experiment'})
    finally:store.close()


def _hypothesis_body(worker='worker',evidence='E-source'):
    return {'worker':worker,'lane':'accounting','operator':'cycle_value_conservation',
        'property':'round trip cannot create assets','targets':[],'attacker_capabilities':[],
        'preconditions':[],'sequence':[],'expected_delta':'no gain','falsifier':'positive gain',
        'evidence':[evidence],'contradictions':[],'parents':[],'uncertainty':.5,'impact':.8,
        'reachability':.8,'novelty':.5,'information_gain':.7,'experiment_cost':.3}


def test_host_reducer_requires_all_gates_and_fresh_claim_review(tmp_path):
    _,_,store,_,_=fixture(tmp_path)
    try:
        def evidence(worker,name,kind='command'):
            return store.observe(worker,kind,name,b'{}',baseline_sha='b',state_before=name).id
        source=evidence('worker','source','source');commands={x:evidence('worker' if x!='r' else 'replayer',x) for x in ('w','c','r','i')}
        h=ledger.append(store,'hypothesis','worker',_hypothesis_body(evidence=source))
        m=ledger.append(store,'materialization','worker',{'hypothesis':h['id'],'intent_sequence':[{'action':'deposit then withdraw'}],'calls':[{'target':'0x'+'11'*20}],'evidence':[source]})
        common={'hypothesis':h['id'],'materialization':m['id'],'baseline':'b','graph_revision':'g','production_integrity':True,'harness_artifacts':{}}
        w=ledger.append(store,'experiment','worker',common|{'campaign':'w','campaign_worker':'worker','command':commands['w'],'role':'witness','related':None,'state_before':'s1','outcome':'comparison_violation_observed','witness':{'property':'p','counterexample_artifact':'a'*64}})
        ledger.append(store,'experiment','worker',common|{'campaign':'c','campaign_worker':'worker','command':commands['c'],'role':'control','related':w['id'],'state_before':'s2','outcome':'bounded_negative','witness':None})
        store.event('worker.started',worker='replayer',parents=['worker'],generation=1,slot=0,blind=False)
        ledger.append(store,'experiment','replayer',common|{'campaign':'r','campaign_worker':'replayer','command':commands['r'],'role':'replay','related':w['id'],'state_before':'s3','outcome':'comparison_violation_observed','witness':w['witness']})
        ledger.append(store,'experiment','worker',common|{'campaign':'i','campaign_worker':'worker','command':commands['i'],'role':'impact','related':w['id'],'state_before':'s4','outcome':'comparison_violation_observed','witness':w['witness'],'impact':'bounded asset loss'})
        row=ledger.derive(store,h);assert row.status=='inconclusive' and not row.gates['fresh_review']
        store.event('worker.started',worker='reviewer',parents=['replayer'],generation=2,slot=0,blind=False)
        all_evidence=[source,*commands.values()]
        store.save_candidate(Candidate(id='reviewer',generation=2,slot=0,parents=['replayer'],blind=False,status='complete',answer='review',evidence=all_evidence))
        bundle=ledger.support_bundles(store,h,worker='reviewer')[0];artifact=store.put(b'review')
        ledger.record_review(store,hypothesis_id=h['id'],bundle_digest=bundle['bundle_digest'],reviewer_candidate='reviewer',reviewer_actor='verify/reviewer',exposed_evidence=all_evidence,cited_evidence=[commands['w'],commands['c'],commands['r'],commands['i']],verdict='supported',reason='complete causal chain',artifact=artifact)
        row=ledger.derive(store,h);assert row.status=='reportable' and row.gates['fresh_review']
        discoveries=result_discoveries([store.candidate('reviewer')],{},store,session_candidates=store.candidates())
        assert discoveries[0]['reporting_candidate']=='reviewer' and set(discoveries[0]['evidence'])<=set(all_evidence)
        # A later alternative impact creates another bundle but cannot churn
        # or invalidate the exact reviewed support closure.
        i2=evidence('worker','i2');all_evidence.append(i2)
        ledger.append(store,'experiment','worker',common|{'campaign':'i2','campaign_worker':'worker','command':i2,'role':'impact','related':w['id'],'state_before':'s5','outcome':'comparison_violation_observed','witness':w['witness'],'impact':'alternative bounded loss'})
        bundles=ledger.support_bundles(store,h);assert len(bundles)==2
        assert ledger.bundle_review_state(store,h['id'],bundle['bundle_digest'])=='supported'
        assert any(ledger.bundle_review_state(store,h['id'],b['bundle_digest'])=='missing' for b in bundles if b['bundle_digest']!=bundle['bundle_digest'])
        assert ledger.derive(store,h).status=='reportable'
        ledger.record_review(store,hypothesis_id=h['id'],bundle_digest=bundle['bundle_digest'],reviewer_candidate='reviewer',reviewer_actor='verify/reviewer',exposed_evidence=all_evidence,cited_evidence=[commands['c']],verdict='contradicted',reason='conflicting control interpretation',artifact=artifact)
        row=ledger.derive(store,h);assert row.status=='inconclusive' and row.gates['review_state']=='disputed'
    finally:store.close()


def test_lineage_projection_hides_blind_siblings(tmp_path):
    _,_,store,_,_=fixture(tmp_path)
    try:
        store.event('worker.started',worker='left',parents=[],generation=0,slot=1,blind=True)
        store.event('worker.started',worker='right',parents=[],generation=0,slot=2,blind=True)
        store.event('worker.started',worker='child',parents=['left'],generation=1,slot=0,blind=False)
        left=ledger.append(store,'hypothesis','left',_hypothesis_body('left'))
        right=ledger.append(store,'hypothesis','right',_hypothesis_body('right')|{'property':'sibling secret'})
        visible={x['id'] for x in ledger.visible_records(store,'child')}
        assert left['id'] in visible and right['id'] not in visible
        with pytest.raises(PermissionError):ledger.require_visible(store,'child',right['id'])
        shared=ledger.append(store,'hypothesis','worker',_hypothesis_body('worker')|{'property':'shared parent property'})
        store.event('worker.started',worker='branch-left',parents=['worker'],generation=1,slot=3,blind=False)
        store.event('worker.started',worker='branch-right',parents=['worker'],generation=1,slot=4,blind=False)
        ledger.append(store,'materialization','branch-left',{'hypothesis':shared['id'],'intent_sequence':[{'action':'left-only'}],'calls':[],'evidence':[]})
        projected={x.id:x for x in ledger.hypotheses(store,worker='branch-right')}
        assert projected[shared['id']].status=='proposed'
    finally:store.close()


def test_legacy_read_only_session_never_attempts_migration(tmp_path):
    path=tmp_path/'legacy';store=Store(path);store.initialize('legacy',Config().model_dump(),tmp_path);store.close()
    db=sqlite3.connect(path/'session.sqlite')
    for table in ('security_links','security_records','approval_requests'):db.execute(f'DROP TABLE {table}')
    db.execute('PRAGMA user_version=12');db.commit();db.close()
    old=Store(path,readonly=True)
    try:
        assert old.schema_version()==12 and not old.has_table('security_records')
        assert ledger.aggregate(old)['legacy']['read_only']
    finally:old.close()
    upgraded=Store(path)
    try:assert upgraded.schema_version()==13 and upgraded.has_table('security_records')
    finally:upgraded.close()


@pytest.mark.asyncio
async def test_interactive_approval_is_durable_and_pauses_clock(tmp_path):
    _,_,store,_,runner=fixture(tmp_path,approval='interactive')
    try:
        task=asyncio.create_task(authorize(runner,'run',{'argv':['python3','-c','print(1)']}))
        other=asyncio.create_task(authorize(runner,'run',{'argv':['python3','-c','print(2)']}))
        for _ in range(50):
            pending=list_requests(store,pending_only=True)
            if len(pending)==2:break
            await asyncio.sleep(.02)
        assert len(pending)==2 and runner.budget._paused_at is not None and runner.budget._pause_count==2
        await asyncio.to_thread(resolve_path,store.path,pending[0]['id'],'once')
        await asyncio.sleep(.25)
        assert runner.budget._paused_at is not None and runner.budget._pause_count==1
        await asyncio.to_thread(resolve_path,store.path,pending[1]['id'],'once')
        await asyncio.gather(task,other)
        assert {x['status'] for x in list_requests(store)}=={'consumed'}
        assert runner.budget._paused_at is None and runner.budget._pause_count==0 and runner.budget._paused_total>0
    finally:store.close()


def test_replay_bundle_is_content_addressed_visible_and_pristine(tmp_path):
    _,_,store,workspace,runner=fixture(tmp_path)
    try:
        harness=b'contract ReplayHarness {}\n';sha=store.put(harness);path='test/aarsa-generated/ReplayHarness.t.sol'
        store.set_meta('v6/campaigns/worker',[{'id':'campaign-w','tool':'foundry','arguments':['--match-contract','^ReplayHarness$','--json'],
            'cwd':'.','artifact_paths':[path],'artifacts':{path:{'sha':sha,'bytes':len(harness)}},'artifact_before':{},
            'environment':{},'effective_configuration':{},'timeout':10,'property':None,'binding':{},
            'baseline':digest(dumps(workspace.baseline()).encode())}])
        witness={'property':'p','comparison':'value_comparison','reason':'candidate creates excess realizable value','counterexample_artifact':'a'*64}
        exp=ledger.append(store,'experiment','worker',{'hypothesis':'H','campaign':'campaign-w','campaign_worker':'worker','command':'E','role':'witness','related':None,'baseline':'b','state_before':'s','outcome':'comparison_violation_observed','witness':witness})
        store.set_meta('v12/security/feedback/worker',[{'campaign':'campaign-w','outcome':'comparison_violation_observed','witness':witness,'candidate':'C','graph_revision':'G'}])
        bundle=create_bundle(runner,exp['id']);assert bundle['artifacts'][path]['sha']==sha
        store.event('worker.started',worker='child',parents=['worker'],generation=1,slot=0,blind=False)
        child_root=store.path/'child';workspace.checkout(child_root)
        child=ToolRunner(store,workspace,child_root,'child',Budget(store,Config.model_validate(store.info()['config']).budget),domain_tools=load_cartridge('security').tools)
        assert ledger.require_visible(store,'child',bundle['id'])['source_campaign']=='campaign-w'
        _require_pristine(child,{path});(child_root/'unexpected.txt').write_text('mutable state')
        with pytest.raises(ValueError,match='non-baseline'):_require_pristine(child,{path})
    finally:store.close()


def test_strict_native_schemas_and_findings_rows(tmp_path):
    cartridge=load_cartridge('security')
    for tool in (x for x in cartridge.tools if x.parameters_schema):
        def walk(schema):
            if 'anyOf' in schema:
                for item in schema['anyOf']:walk(item)
            elif schema.get('type')=='object':
                assert schema['additionalProperties'] is False
                assert set(schema['required'])==set(schema['properties'])
                for item in schema['properties'].values():walk(item)
            elif schema.get('type')=='array':walk(schema['items'])
        walk(tool.parameters_schema)
    row={'id':'H','status':'replayed','property':'asset conservation','authority':'host',
        'gates':{'materialization':True,'witness':True,'causal_control':True,'independent_replays':{'observed':1,'required':1},'impact':False,'fresh_review':False}}
    assert rows_for('findings',[row])[0][0]=='H'


def test_phase_budgets_apply_only_to_v13_semantic_policy(tmp_path):
    _,_,store,_,runner=fixture(tmp_path,policy='contextual_v9')
    try:
        store.set_meta('security/worker_phase/worker','experiments')
        assert runner.budget._security_phase('worker/worker')=='experiments'
        from aarsa.security.scheduler import filter_actions
        cfg=Config.model_validate(store.info()['config']);limit=runner.budget._phase_limits('model')
        store.set_meta('security/phase_usage',{'model':{'calls':limit['calls'],'tokens':0,'cost':0.0}})
        action=InvestigationAction(operator='discover',target='x',provider='p',domain='security',cost=Cost(calls=1,tokens=1),niche='discover:x')
        assert filter_actions(store,cfg,[Proposal(action,())],budget=runner.budget,leases={})==[]
        validation=runner.budget._phase_limits('validation')
        verify=InvestigationAction(operator='verify',target='bundle',provider='p',domain='security',cost=Cost(calls=1,tokens=1),niche='security-review:b',review_target='b')
        leases={'active':{'phase':'validation','calls':max(0,validation['calls']-1),'tokens':0,'dollars':0}}
        assert filter_actions(store,cfg,[Proposal(verify,())],budget=runner.budget,leases=leases)==[]
    finally:store.close()
    other=tmp_path/'other';_,_,store,_,runner=fixture(other,policy='classic')
    try:assert runner.budget._security_phase('worker/worker') is None
    finally:store.close()


@pytest.mark.asyncio
async def test_host_review_records_are_not_model_readable(tmp_path):
    _,_,store,_,runner=fixture(tmp_path)
    try:
        review=ledger.append(store,'review','worker',{'hypothesis_id':'H','bundle_digest':'B','assessment_status':'valid'})
        result=await runner.action(Action(name='security_experiment',args={'op':'inspect','id':review['id'],'binding':None}))
        assert 'host-only' in result['error']
    finally:store.close()


def test_witness_request_requires_materialization():
    from aarsa.security.models import ExperimentRequest
    with pytest.raises(ValueError,match='materialization'):
        ExperimentRequest(hypothesis='H',campaign='C',role='witness')


@pytest.mark.asyncio
async def test_binding_rejects_unrelated_materialization_and_control_baseline(tmp_path):
    _,_,store,workspace,runner=fixture(tmp_path)
    try:
        source=(await runner.action(Action(name='read',args={'path':'Vault.sol','start':1,'end':2})))['id']
        h1=ledger.append(store,'hypothesis','worker',_hypothesis_body(evidence=source));h2=ledger.append(store,'hypothesis','worker',_hypothesis_body(evidence=source)|{'property':'other'})
        m1=ledger.append(store,'materialization','worker',{'hypothesis':h1['id'],'intent_sequence':[],'calls':[],'evidence':[source]})
        m2=ledger.append(store,'materialization','worker',{'hypothesis':h2['id'],'intent_sequence':[],'calls':[],'evidence':[source]})
        baseline=digest(dumps(workspace.baseline()).encode())
        def command(name):
            out=store.put(b'{}');err=store.put(b'');record={'stdout_artifact':out,'stderr_artifact':err,'exit_code':0,'timed_out':False,'truncated':False,'stdout':'{}','stderr':''}
            return runner.observe('command',name,dumps(record).encode(),baseline_sha=baseline,state_before='s-'+name,state_after='s-'+name,stdout_artifact=out,stderr_artifact=err,exit_code=0,timed_out=False,truncated=False)['id']
        cw,cc=command('w'),command('c')
        witness={'property':'p','counterexample_artifact':'a'*64}
        rows=[{'id':'cw','tool':'foundry','command':cw,'baseline':baseline,'state_before':'s-w','status':'tests_passed_observed','changed_production':False,'binding':{'graph_revision':'g'},'property':'p','environment':{},'effective_configuration':{}},
            {'id':'cc','tool':'foundry','command':cc,'baseline':'different','state_before':'s-c','status':'tests_passed_observed','changed_production':False,'binding':{'graph_revision':'g'},'property':'p','environment':{},'effective_configuration':{}}]
        store.set_meta('v6/campaigns/worker',rows)
        store.set_meta('v12/security/feedback/worker',[{'campaign':'cw','outcome':'comparison_violation_observed','witness':witness},{'campaign':'cc','outcome':'bounded_negative','witness':None}])
        with pytest.raises(ValueError,match='another hypothesis'):
            ledger.bind_experiment(runner,{'hypothesis':h1['id'],'campaign':'cw','role':'witness','materialization':m2['id']})
        bound=ledger.bind_experiment(runner,{'hypothesis':h1['id'],'campaign':'cw','role':'witness','materialization':m1['id']})
        with pytest.raises(ValueError,match='baseline'):
            ledger.bind_experiment(runner,{'hypothesis':h1['id'],'campaign':'cc','role':'control','related':bound['id']})
    finally:store.close()


@pytest.mark.asyncio
async def test_reportable_bundle_reaches_withheld_grader(tmp_path):
    _,cfg,store,_,_=fixture(tmp_path)
    try:
        def ev(worker,name,kind='command'):
            return store.observe(worker,kind,name,b'{}',baseline_sha='b',state_before=name).id
        source=ev('origin','source','source');commands={name:ev('replay' if name=='r' else 'origin',name) for name in ('w','c','r','i')}
        store.event('worker.started',worker='origin',parents=[],generation=0,slot=0,blind=False)
        h=ledger.append(store,'hypothesis','origin',_hypothesis_body('origin',source))
        m=ledger.append(store,'materialization','origin',{'hypothesis':h['id'],'intent_sequence':[{'action':'round trip'}],'calls':[],'evidence':[source]})
        common={'hypothesis':h['id'],'materialization':m['id'],'baseline':'b','graph_revision':'g','production_integrity':True,'harness_artifacts':{}}
        witness=ledger.append(store,'experiment','origin',common|{'campaign':'w','campaign_worker':'origin','command':commands['w'],'role':'witness','related':None,'outcome':'comparison_violation_observed','witness':{'property':'p','counterexample_artifact':'a'*64}})
        ledger.append(store,'experiment','origin',common|{'campaign':'c','campaign_worker':'origin','command':commands['c'],'role':'control','related':witness['id'],'outcome':'bounded_negative','witness':None})
        store.event('worker.started',worker='replay',parents=['origin'],generation=1,slot=0,blind=False)
        ledger.append(store,'experiment','replay',common|{'campaign':'r','campaign_worker':'replay','command':commands['r'],'role':'replay','related':witness['id'],'outcome':'comparison_violation_observed','witness':witness['witness']})
        ledger.append(store,'experiment','origin',common|{'campaign':'i','campaign_worker':'origin','command':commands['i'],'role':'impact','related':witness['id'],'outcome':'comparison_violation_observed','witness':witness['witness'],'impact':'loss'})
        store.event('worker.started',worker='reporter',parents=['replay'],generation=2,slot=0,blind=False)
        owned=[source,*commands.values()]
        store.save_candidate(Candidate(id='reporter',generation=2,slot=0,parents=['replay'],blind=False,status='complete',answer='validated finding',evidence=owned))
        bundle=ledger.support_bundles(store,h,worker='reporter')[0]
        ledger.record_review(store,hypothesis_id=h['id'],bundle_digest=bundle['bundle_digest'],reviewer_candidate='reporter',reviewer_actor='verify/reporter',exposed_evidence=owned,cited_evidence=list(commands.values()),verdict='supported',reason='fixture support',artifact=store.put(b'review'))
        discoveries=result_discoveries([store.candidate('reporter')],{},store,session_candidates=store.candidates())
        result=Result(session=store.info()['id'],task='fixture',stop_reason='complete',answer='done',selected='reporter',candidates=['reporter'],discoveries=discoveries)
        oracle=tmp_path/'oracle';oracle.mkdir();(oracle/'grade.py').write_text("import json,os\np=json.load(open(os.environ['AARSA_FINDINGS']))\nprint(json.dumps({'assessments':[{'claim_id':c['claim_id'],'verdict':'accepted','root_cause':'RC-1','rationale':'fixture'} for c in p['claims']]}))\n")
        from aarsa.security_benchmark import grade_security
        graded=await grade_security(store,cfg,result,oracle,['python3','{grader}/grade.py'],['RC-1'])
        assert graded['pass'] and graded['security']['root_cause_recall']==1
    finally:store.close()


@pytest.mark.asyncio
async def test_verifier_writes_bundle_bound_review_from_chain_bound_commands(tmp_path):
    _,cfg,store,workspace,runner=fixture(tmp_path)
    try:
        source=(await runner.action(Action(name='read',args={'path':'Vault.sol','start':1,'end':2})))['id']
        baseline=digest(dumps(workspace.baseline()).encode())
        def command(name,worker='worker'):
            stdout=store.put(b'{}');stderr=store.put(b'')
            record={'elapsed_seconds':0,'timeout_seconds':1,'stdout_artifact':stdout,'stderr_artifact':stderr,
                'env_overrides':{},'argv':['python3'], 'cwd':'.','exit_code':0,'timed_out':False,'truncated':False,
                'stdout':'{}','stderr':''}
            return store.observe(worker,'command',name,dumps(record).encode(),baseline_sha=baseline,state_before='harness-'+name,
                state_after='harness-'+name,stdout_artifact=stdout,stderr_artifact=stderr,exit_code=0,timed_out=False,truncated=False).id
        commands={name:command(name,'replay' if name=='r' else 'worker') for name in ('w','c','r','i')}
        h=ledger.append(store,'hypothesis','worker',_hypothesis_body(evidence=source))
        m=ledger.append(store,'materialization','worker',{'hypothesis':h['id'],'intent_sequence':[{'action':'round trip'}],'calls':[],'evidence':[source]})
        common={'hypothesis':h['id'],'materialization':m['id'],'baseline':baseline,'graph_revision':'g','production_integrity':True,'harness_artifacts':{}}
        witness=ledger.append(store,'experiment','worker',common|{'campaign':'w','campaign_worker':'worker','command':commands['w'],'role':'witness','related':None,'outcome':'comparison_violation_observed','witness':{'property':'p','counterexample_artifact':'a'*64}})
        ledger.append(store,'experiment','worker',common|{'campaign':'c','campaign_worker':'worker','command':commands['c'],'role':'control','related':witness['id'],'outcome':'bounded_negative','witness':None})
        store.event('worker.started',worker='replay',parents=['worker'],generation=1,slot=0,blind=False)
        ledger.append(store,'experiment','replay',common|{'campaign':'r','campaign_worker':'replay','command':commands['r'],'role':'replay','related':witness['id'],'outcome':'comparison_violation_observed','witness':witness['witness']})
        ledger.append(store,'experiment','worker',common|{'campaign':'i','campaign_worker':'worker','command':commands['i'],'role':'impact','related':witness['id'],'outcome':'comparison_violation_observed','witness':witness['witness'],'impact':'loss'})
        store.event('worker.started',worker='reporter',parents=['replay'],generation=2,slot=0,blind=False)
        owned=[source,*commands.values()]
        candidate=Candidate(id='reporter',generation=2,slot=0,parents=['replay'],blind=False,status='complete',answer='candidate',evidence=owned)
        store.save_candidate(candidate);bundle=ledger.support_bundles(store,h,worker='reporter')[0]
        class Reviewer:
            config=cfg.provider
            async def complete(self,system,prompt,max_tokens,timeout):
                packet=__import__('json').loads(prompt);target=packet['v13_bundles'][0]
                value={'critique':'bounded review','disputed':[],'experiments':[],'claim_assessments':[],
                    'v13_assessments':[{'hypothesis_id':target['hypothesis_id'],'bundle_digest':target['bundle_digest'],
                        'verdict':'supported','evidence':target['command_ids'],'reason':'all selected controls observed'}]}
                return Completion(dumps(value),100,40)
            async def close(self):pass
        verify_cfg=cfg.model_copy(deep=True);verify_cfg.verify.enabled=True;verify_cfg.verify.adversarial=True
        verifier=Verifier(store,workspace,Budget(store,verify_cfg.budget),verify_cfg,Reviewer(),load_cartridge('security'))
        await verifier.review(candidate,'fixture',adversarial=True,v13_bundle_digest=bundle['bundle_digest'])
        assert ledger.derive(store,h).status=='reportable'
    finally:store.close()
