"""V5 acceptance tests. Local synthetic data only; no live models or chains."""
from __future__ import annotations
import asyncio
import json
import sys
import pytest
from aarsa.config import Config,ProviderConfig,BudgetConfig,with_mode
from aarsa.engine import Engine,new_session
from aarsa.schema import Action,Candidate,Hypothesis
from aarsa.tools import ToolRunner
from aarsa.workspace import Workspace
from aarsa.budget import Budget
from aarsa.cartridges import load_cartridge
from aarsa.property_lab import evaluate_relation,parent_fragments,summarize
from aarsa.providers import Completion
from aarsa.session import inspect
from aarsa.result_report import report_details

SOURCE='contract Counter {\n // Expected to preserve the recorded value.\n uint256 public count;\n function value() public view returns (uint256) { return count; }\n}\n'

@pytest.fixture
def setup(tmp_path):
    root=tmp_path/'project';root.mkdir();(root/'Counter.sol').write_text(SOURCE)
    (root/'Reference.sol').write_text(SOURCE.replace('Counter','Reference').replace('count;','other;'))
    (root/'foundry.toml').write_text('[profile.default]\n')
    cfg=with_mode(Config(cartridge='security',provider=ProviderConfig(kind='demo',model='v5-fixture',base_url='https://v5-fixture.invalid/v1'),budget=BudgetConfig(calls=40,tokens=1000000,seconds=20,output_tokens=1024)),'direct')
    cfg.interactive.min_request_interval=0;cfg.context.max_turns=10;cfg.verify.enabled=False;cfg.verify.adversarial=False;cfg.selection.comparative=False;cfg.scouts=False;cfg.interventions=False
    cfg.security.review_scope=['Counter.sol'];cfg.tools.execution='trusted';cfg.tools.allowed_commands=['python3']
    return root,tmp_path/'state',cfg

class Mock:
    def __init__(self,p,fn):self.config=p;self.fn=fn
    async def complete(self,system,prompt,max_tokens,timeout):return Completion(json.dumps(self.fn(json.loads(prompt))),40,30)
    async def close(self):pass

def runner(s,cfg,name,history=False,evidence=(),read_only=False):
    actual=Config.model_validate(s.info()['config']);ws=Workspace(s,actual.tools);p=s.path/name;ws.checkout(p)
    return ToolRunner(s,ws,p,name,Budget(s,cfg.budget),evidence,read_only=read_only,domain_tools=load_cartridge('security').tools,project_history=history)

async def act(r,name,**args):return await r.action(Action(name=name,args=args))
async def read(r,path='Counter.sol'):return await act(r,'read',path=path,start=1,end=5)
async def query(r,op,**kw):
    out=await act(r,'research_query',op=op,**kw);assert 'error' not in out,out
    return json.loads(r.store.get(out['artifact']))

def property_args(eid,title='Counter observation consistency',**kw):
    return dict(kind='property',title=title,details={'statement':'Before and after observations are equal.','specification':'Read-only observation must not change value.','conditions':'Local fixture with no writes.','units':'counter units'},evidence=[eid] if eid else [],relation={'operator':'equal','left':'before','right':'after'},**kw)

async def record(r,eid=None,**kw):return await act(r,'research_record',**property_args(eid,**kw))
async def command(r,data,exit_code=0):
    return await act(r,'run',argv=['python3','-c',f'import sys; print({json.dumps(data)!r}); sys.exit({exit_code})'])

@pytest.mark.asyncio
async def test_record_schema_scope_and_immutable_revisions(setup):
    root,home,cfg=setup;s=new_session(home,'Local property review',cfg,root)
    try:
        r=runner(s,cfg,'a');e=await read(r);p=await record(r,e['id']);assert p['kind']=='research_record',p
        assert (await record(r,e['id']))['id']==p['id']
        e2=await read(r);assert (await record(r,e2['id']))['id']==p['id']
        rev=await record(r,e['id'],title='Refined consistency property',supersedes=p['id']);assert rev['id']!=p['id']
        bad=property_args(e['id']);bad['details']['incorrect']='unexpected';assert 'error' in await act(r,'research_record',**bad)
        assert 'error' in await act(r,'research_record',**property_args(p['id']))
        assert 'error' in await act(r,'research_record',**(property_args(e['id'])|{'status':'verified'}))
        schema=await query(r,'record_schema');assert 'conversion' in schema['kinds'] and 'monotone_up' in schema['operators']
        excluded=await read(r,'Reference.sol');assert 'error' not in await record(r,excluded['id'],title='Out of scope')
        prog=await query(r,'property_progress');assert prog['source_linked_properties']==2 and prog['unobserved_properties']==2
        assert len([x for x in prog['rows'] if x['kind']=='property'])==3
        assert all('not proof' in x['authority'] for x in prog['rows'])
    finally:s.close()

@pytest.mark.asyncio
async def test_blind_isolation_and_source_version_binding(setup):
    root,home,cfg=setup;s=new_session(home,'Local review',cfg,root)
    try:
        a=runner(s,cfg,'a');b=runner(s,cfg,'b');e=await read(a);p=await record(a,e['id']);assert 'error' not in p,p
        assert 'error' in await record(b,e['id'])
        assert (await query(b,'records'))['total']==0
        assert 'error' in await act(b,'artifact',id=p['id'])
        (a.root/'Counter.sol').write_text(SOURCE+'// changed\n');changed=await read(a)
        assert 'error' in await record(a,changed['id'])
        cmd=await command(a,{'before':'1','after':'1'});assert 'error' not in cmd,cmd
        assert 'error' in await act(a,'property_check',property=p['id'],command=cmd['id'])
    finally:s.close()

@pytest.mark.parametrize('operator,data,holds',[
    ('equal',{'x':'0.1','y':'1/10'},True),('le',{'x':1,'y':0},False),('ge',{'x':'1/3','y':'0.3333333333333333333333'},True),
    ('sum_le',{'x':['0.1','0.2'],'y':'0.3'},True),('monotone_up',{'x':[0,1,1,0]},False),('monotone_down',{'x':['3/2','1','0.99']},True),
])
def test_exact_relation(operator,data,holds):
    relation={'operator':operator,'left':'x','right':None if operator.startswith('monotone_') else 'y'}
    assert evaluate_relation(relation,data)['holds'] is holds

@pytest.mark.parametrize('data',[{'x':True,'y':1},{'x':0.1,'y':'0.1'},{'x':'1/0','y':0},{'x':'NaN','y':0},{'x':'9'*129,'y':0}])
def test_reject_ambiguous_numeric_data(data):
    with pytest.raises(ValueError):evaluate_relation({'operator':'equal','left':'x','right':'y'},data)

@pytest.mark.asyncio
async def test_local_command_trace_and_negative_results(setup):
    root,home,cfg=setup;s=new_session(home,'Local review',cfg,root)
    try:
        r=runner(s,cfg,'a');e=await read(r);p=await record(r,e['id']);assert 'error' not in p,p
        cmd=await command(r,{'before':'0.1','after':'1/10'});assert 'error' not in cmd,cmd
        check=await act(r,'property_check',property=p['id'],command=cmd['id']);assert check['kind']=='property_check',check
        assert json.loads(s.get(check['artifact']))['observation']['holds']
        assert (await act(r,'property_check',property=p['id'],command=cmd['id']))['id']==check['id']
        negative=await command(r,{'before':1,'after':2});chk2=await act(r,'property_check',property=p['id'],command=negative['id']);assert 'error' not in chk2,chk2
        assert json.loads(s.get(chk2['artifact']))['observation']['holds'] is False
        fail=await command(r,{'before':1,'after':1},exit_code=1)
        assert 'error' in await act(r,'property_check',property=p['id'],command=fail['id'])
        exp=await act(r,'research_record',kind='experiment_observation',title='Nonzero exit retained',details={'property':p['id'],'method':'local fixture','observed':'exit nonzero','control':'separate run','limitations':'not a correctness proof'},commands=[fail['id']]);assert 'error' not in exp,exp
        prog=await query(r,'property_progress');assert prog['trace_holds']==1 and prog['trace_violations']==1 and prog['properties_with_completed_experiment']==1
        assert prog['properties_with_trace']==1 and prog['unobserved_properties']==0
        (r.root/'new.txt').write_text('new state')
        assert 'error' in await act(r,'property_check',property=p['id'],command=cmd['id'])
        outsider=runner(s,cfg,'b',evidence=[p['id']]);assert 'error' in await act(outsider,'property_check',property=p['id'],command=negative['id'])
        assert (await query(outsider,'property_progress'))['source_linked_properties']==0
    finally:s.close()

@pytest.mark.asyncio
async def test_trace_rejects_duplicate_fields_and_floats(setup):
    root,home,cfg=setup;s=new_session(home,'Review',cfg,root)
    try:
        r=runner(s,cfg,'a');p=await record(r,(await read(r))['id'])
        for text in ('{"before":1,"before":2,"after":2}','{"before":1.0,"after":1}','{"before":NaN,"after":1}'):
            c=await act(r,'run',argv=['python3','-c',f'print({text!r})']);assert 'error' not in c,c
            assert 'error' in await act(r,'property_check',property=p['id'],command=c['id'])
    finally:s.close()

@pytest.mark.asyncio
async def test_no_proof_from_a_research_record(setup):
    from aarsa.verification import Verifier
    root,home,cfg=setup;s=new_session(home,'Review',cfg,root)
    try:
        r=runner(s,cfg,'a');e=await read(r);p=await record(r,e['id']);cmd=await command(r,{'before':1,'after':1});ch=await act(r,'property_check',property=p['id'],command=cmd['id'])
        c=Candidate(id='candidate',generation=1,slot=0,parents=[],blind=False,status='complete',answer='Observation',evidence=sorted(r.allowed),hypotheses=[Hypothesis(claim='The property is proved',status='supported',evidence=[ch['id']])])
        v=Verifier(s,r.workspace,r.budget,Config.model_validate(s.info()['config']),Mock(cfg.provider,lambda d:{}),load_cartridge('security'))
        review=await v.review(c,'Review',adversarial=False)
        assert review.integrity_status=='pass' and review.applicability_status=='fail' and ch['id'] in review.historical_evidence
        c2=c.model_copy(update={'evidence':[p['id']], 'hypotheses':[]});bad=await v.review(c2,'Review',adversarial=False);assert bad.integrity_status=='fail'
    finally:s.close()

@pytest.mark.asyncio
async def test_history_version_and_blind_record_isolation(setup):
    root,home,cfg=setup;s=new_session(home,'Review',cfg,root)
    try:
        r=runner(s,cfg,'a');p=await record(r,(await read(r))['id']);prior={'session':s.path.name,'answer':'Earlier local review','task':'Review'}
    finally:s.close()
    (root/'Counter.sol').write_text(SOURCE+'// new version\n');n=new_session(home,'Revisit',cfg,root,last_investigation=prior)
    try:
        a=runner(n,cfg,'a',history=True);b=runner(n,cfg,'b');hist=await query(a,'historical_records');assert hist['total']==1 and hist['rows'][0]['id']==p['id'] and not hist['rows'][0]['same_source_versions']
        assert 'error' in await act(b,'research_query',op='historical_records');assert (await query(a,'records'))['total']==0
        assert 'error' in await act(a,'artifact',id=p['id'])
    finally:n.close()

@pytest.mark.asyncio
async def test_reference_and_assumption_navigation(setup):
    root,home,cfg=setup;s=new_session(home,'Review',cfg,root)
    try:
        a=runner(s,cfg,'a');hints=await query(a,'assumption_hints');assert hints['total']==1 and hints['rows'][0]['line']==2
        first=await read(a);second=await read(a,'Reference.sol');diff=await query(a,'reference_diff',left=first['id'],right=second['id']);assert diff['total']>0 and any('contract Reference' in row['text'] for row in diff['rows'])
        assert 'semantic' in diff['note']
        b=runner(s,cfg,'b');assert 'error' in await act(b,'research_query',op='reference_diff',left=first['id'],right=second['id'])
    finally:s.close()

@pytest.mark.asyncio
async def test_complementary_parent_fragments_include_minority(setup):
    root,home,cfg=setup;s=new_session(home,'Review',cfg,root)
    try:
        candidates=[]
        for name in ('a','b'):
            r=runner(s,cfg,name);e=await read(r);p=await record(r,e['id']);assert 'error' not in p,p
            other=await act(r,'research_record',kind='assumption',title='Distinct '+name,details={'statement':'local assumption '+name,'basis':'documented fixture','conditions':'local','uncertainty':'needs review'},evidence=[e['id']]);assert 'error' not in other,other
            candidates.append(Candidate(id=name,generation=1,slot=0,parents=[],blind=False,evidence=sorted(r.allowed),status='complete'))
        fragments=parent_fragments(s,candidates,'local observation');assert {x['parent'] for x in fragments}=={'a','b'}
        assert len({x['fingerprint'] for x in fragments})==len(fragments)
        total=summarize(s,{e for c in candidates for e in c.evidence},s.meta('baseline'));assert total['source_linked_properties']==1 and total['counts']['assumption']==2
    finally:s.close()

@pytest.mark.asyncio
async def test_broad_review_with_source_but_no_properties_reports_incomplete(setup):
    root,home,cfg=setup;s=new_session(home,'Audit this repo',cfg,root)
    try:
        def fn(d):return {'actions':[{'name':'read','args':{'path':'Counter.sol','start':1,'end':5}}]} if d.get('turn')==1 else {'answer':'Source observed.','done':True}
        res=await Engine(s,lambda p,x:Mock(p,fn)).run()
        assert res.diagnostics['audit_coverage']['fully_read_files']==1
        assert res.diagnostics['property_progress']['source_linked_properties']==0
        assert 'Property-driven review remains incomplete' in res.answer
        assert 'not semantic review' in report_details(res,s)
    finally:s.close()

@pytest.mark.asyncio
async def test_end_to_end_property_work_and_frontend_read_model(setup):
    root,home,cfg=setup;s=new_session(home,'Audit this repo',cfg,root)
    def fn(d):
        t=d['turn'];obs=d.get('observations',[])
        def last(kind):return [x['id'] for x in obs if x.get('kind')==kind][-1]
        if t==1:return {'actions':[{'name':'read','args':{'path':'Counter.sol','start':1,'end':5}}]}
        if t==2:return {'actions':[{'name':'research_record','args':property_args(last('source'))}]}
        if t==3:return {'actions':[{'name':'run','args':{'argv':['python3','-c','print(\'{"before":"1","after":"1"}\')']}}]}
        if t==4:return {'actions':[{'name':'property_check','args':{'property':last('research_record'),'command':last('command')}}]}
        return {'answer':'Local consistency trace observed; broader behavior unverified.','done':True}
    try:
        res=await Engine(s,lambda p,x:Mock(p,fn)).run();progress=res.diagnostics['property_progress'];assert progress['source_linked_properties']==1 and progress['trace_holds']==1, res.model_dump()
        assert res.usage['calls']==5
        assert 'Property-driven research' in report_details(res,s)
        from aarsa.ui_state import rows_for
        rows=rows_for('properties',inspect(s,'properties'));assert any('trace_check' in title for _,title,_ in rows);assert any('Counter.sol:1-5' in desc for _,_,desc in rows)
        assert any(e['kind']=='research.trace_checked' for e in s.events(limit=1000))
    finally:s.close()

@pytest.mark.asyncio
async def test_real_terminal_property_browser_and_escape(setup):
    from prompt_toolkit.input import create_pipe_input
    from aarsa.terminal import TerminalApp
    from aarsa.runtime import ThreadedSessionController
    from test_terminal_v11 import Output,until
    root,home,cfg=setup;cfg.security.full_review=False;cfg.context.max_turns=8;cfg.interactive.agent_turns=8
    def fn(d):
        if d['turn']==1:return {'actions':[{'name':'read','args':{'path':'Counter.sol','start':1,'end':5}}]}
        if d['turn']==2:return {'actions':[{'name':'research_record','args':property_args(next(x['id'] for x in d['observations'] if x.get('kind')=='source'))}]}
        return {'done':True,'answer':'Research record stored.'}
    controller=ThreadedSessionController(home,root,cfg,lambda s:Engine(s,lambda p,r:Mock(p,fn)))
    with create_pipe_input() as inp:
        app=TerminalApp(home,root,cfg,controller=controller,input=inp,output=Output(32,105));task=asyncio.create_task(app.run_async())
        try:
            await until(lambda:app.app.is_running)
            inp.send_text('/agent Inspect Counter.sol\r');await until(lambda:'Research record stored.' in app.log.text and not app._live,10)
            assert 'Research record [property]' in app.log.text and 'Property-driven research' in app.log.text
            before=controller.store.usage()['calls'];inp.send_text('/properties\r');await until(lambda:app.modal=='picker')
            assert 'Counter observation consistency' in app.picker_matches()[0][1]
            inp.send_text('\r');await until(lambda:app.modal=='inspect');inp.send_text('\x1b');await until(lambda:app.modal is None)
            assert controller.store.usage()['calls']==before
            inp.send_text('abc\x7f');await until(lambda:app.entry.text=='ab')
            inp.send_text('\x11');await task
        finally:
            if not task.done():app.app.exit();await task
