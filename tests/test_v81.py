"""Offline acceptance tests: no external inference or EVM toolchain required."""
from __future__ import annotations
import asyncio,json,zipfile
from pathlib import Path
import pytest
from aarsa.config import PolicyConfig
from aarsa.contextual_policy import ContextualPolicy
from aarsa.portfolio import plan_scores,breadth_order
from aarsa.engine import new_session,Engine
from aarsa.study import attach_plan,load_plan,preflight,report,assess
from aarsa.session import inspect,branch_session,export_session
from aarsa.export_integrity import verify
from aarsa.evaluation_v81 import analyze
from aarsa.program_analysis import cfg_quality
from aarsa.research import _location
from aarsa.schema import Candidate
from aarsa.store import digest
from test_v6 import fixture
from test_v7 import proposal,SourceFixtureProvider
from aarsa.providers import Completion,DemoProvider

EXAMPLES=Path(__file__).resolve().parents[1]/'examples'

@pytest.fixture
def study_fixture(tmp_path):
    root,home,cfg=fixture(tmp_path)
    for p in (EXAMPLES/'v81-study').iterdir():(root/p.name).write_bytes(p.read_bytes())
    plan=load_plan(EXAMPLES/'v81-study-plan.json')
    cfg.policy=PolicyConfig(kind='contextual_v81',max_rollouts=3,lookahead=3)
    cfg.context.max_turns=4
    cfg.budget.concurrency=1
    return root,home,attach_plan(cfg,plan),plan


def test_pinned_preflight_and_drift(study_fixture):
    root,home,cfg,plan=study_fixture
    checked=preflight(root,home,cfg)
    assert len(checked['obligations'])==2 and not home.exists()
    (root/'SPEC.md').write_text('changed')
    with pytest.raises(ValueError,match='document missing or changed'):preflight(root,home,cfg)


def test_scope_and_authority(study_fixture):
    root,home,cfg,plan=study_fixture
    with pytest.raises(ValueError,match='exact pinned'):new_session(home,'Different question',cfg,root)
    cfg.tools.allow_edits=True
    with pytest.raises(ValueError,match='read-only'):cfg.validate_runtime()


class StudyFixtureProvider(DemoProvider):
    async def complete(self,system,prompt,max_tokens,timeout):
        obj=json.loads(prompt)
        if obj.get('role')=='worker':
            assert obj['study_plan']['id']
            if not obj.get('observations'):
                v={'actions':[{'name':'read','args':{'path':'Counter.sol'}},{'name':'read','args':{'path':'SPEC.md'}}],'done':False}
            else:v={'answer':'Source and specification inspected; controls remain untested.','open_questions':['Independent review required.'],'done':True}
            return Completion(json.dumps(v),max(1,len(prompt)//4),40)
        return await super().complete(system,prompt,max_tokens,timeout)


async def test_study_engine_portfolio_evidence(study_fixture):
    root,home,cfg,plan=study_fixture
    s=new_session(home,plan.research_question,cfg,root,[{'role':'assistant','content':'Do not inherit this'}],last_investigation={'session':'x'})
    try:
        assert s.meta('history')==[] and s.meta('last_investigation') is None
        result=await Engine(s,provider_factory=lambda p,r:StudyFixtureProvider(p)).run()
        assert result.selected
        assert s.info()['checkpoint']['schedule']=='v81_portfolio'
        r=report(s); assert r['summary']['all_anchors_observed']==2
        assert r['summary']['human_validated']==0
        evidence=[e.id for e in s.all_evidence() if e.kind=='source' and any(e.id in c.evidence for c in s.candidates())]
        assert evidence
        with s.lock():
            assess(s,'increment','consistent','Manual source comparison.',evidence[:2])
            assess(s,'increment','undetermined','Control still untested.',[])
        assert report(s)['summary']['assessment_records']==2
        assert report(s)['summary']['human_validated']==0
        assert inspect(s,'compute')['policy']['kind']=='contextual_v81'
        with pytest.raises(ValueError,match='fresh study'):branch_session(home,s,'change question')
        with pytest.raises(ValueError,match='cannot be steered'):Engine(s).steer('change question')
    finally:s.close()


def test_portfolio_looks_ahead_to_delayed_progress():
    a=proposal('setup',['a'],unlock='ready');b=proposal('followup',['b'],dependency='ready');c=proposal('immediate',['c'])
    def row(p,reward,gate=0):return (p,p.action.cost,1.,reward,0.,1.,1.,gate)
    rows=[row(a,.1,1),row(b,10),row(c,2)]
    scores,meta=plan_scores([rows[0],rows[2]],rows,{'calls':2,'tokens':20},[],2,'distinct_findings')
    assert scores[0][1][0].id==a.id and meta['cache_states']>0
    scores,_=plan_scores([rows[0],rows[2]],rows,{'calls':1,'tokens':10},[],2,'distinct_findings')
    assert scores[0][1][0].id==c.id


def test_breadth_and_policy_deduplication():
    assert breadth_order(['a1','a2','b1','c1','b2'],lambda s:s[0])==['a1','b1','c1','a2','b2']
    p=proposal('first',['a']);q=proposal('second',['b'])
    pol=ContextualPolicy(PolicyConfig(kind='contextual_v81',lookahead=3),12)
    a=pol.choose([p,p,q],{'calls':2,'tokens':20},sequence=1)
    b=pol.choose([q,p],{'calls':2,'tokens':20},sequence=1)
    assert a==b and a[1]['planning']['retained_actions']==2


def test_portable_export_detects_tampering(study_fixture,tmp_path):
    root,home,cfg,plan=study_fixture;s=new_session(home,plan.research_question,cfg,root)
    try:
        path=export_session(s,tmp_path/'good.zip');assert verify(path)['status']=='integrity_verified'
        bad=tmp_path/'bad.zip'
        with zipfile.ZipFile(path) as zin,zipfile.ZipFile(bad,'w') as out:
            for n in zin.namelist():out.writestr(n,zin.read(n)+(b'x' if n=='session.sqlite' else b''))
        with pytest.raises(ValueError,match='size mismatch'):verify(bad)
    finally:s.close()


def rows():
    for task in range(12):
        for repeat in (0,1):
            for mode in ('contextual_v81','rsa'):
                yield {'task':str(task),'scale':1,'repeat':repeat,'seed':repeat,'mode':mode,'environment_id':'same','selected':'candidate','stop':'complete','estimated_calls':0,'tokens':500 if mode=='rsa' else 700,'config':{'provider':{'kind':'openai'},'budget':{'calls':10}},'grade':{'security':{'root_causes_expected':2,'root_causes_found':2 if mode=='contextual_v81' else 1,'rejected_claims':0,'unresolved_claims':0,'reported_claims':2}}}


def test_assigned_budget_analysis_clustered_not_token_filtered():
    data=list(rows());r=analyze(data,resamples=100)['comparisons']['rsa']['1.0']
    m=r['deltas_reference_minus_comparator']['root_causes_found'];assert m=={'pairs':24,'tasks':12,'mean_delta':1,'bootstrap_95':[1,1]}
    data[0]['stop']='error';data[0]['selected']=None
    r=analyze(data,resamples=100)['comparisons']['rsa']['1.0'];assert r['assigned_pairs']==24 and r['graded_pairs']==23 and r['excluded']['incomplete_pair']==1
    with pytest.raises(ValueError,match='duplicate'):analyze(data+[data[0]])


def test_source_id_and_cfg_quality():
    raw=b'abc\ndef\n';sha=digest(raw);node={'src':'0:3:7'}
    assert _location(node,'x.sol',raw,sha,[3,7],7)['line']==1
    assert _location(node,'x.sol',raw,sha,[3,7],8) is None
    ns=[{'id':'entry','function':'f','kind':'entry'},{'id':'exit','function':'f','kind':'exit'}]
    es=[{'source':'entry','target':'missing','function':'f'}]
    assert cfg_quality(ns,es)[0]['dangling_edges']==1 and not cfg_quality(ns,es)[0]['structural_graph_intact']


async def test_terminal_study_workflow(study_fixture):
    from aarsa.terminal import TerminalApp
    from prompt_toolkit.input import create_pipe_input
    from test_terminal_v11 import Output,until
    root,home,cfg,plan=study_fixture
    with create_pipe_input() as inp:
        app=TerminalApp(home,root,cfg,input=inp,output=Output());task=asyncio.create_task(app.run_async())
        try:
            await asyncio.sleep(.1)
            inp.send_text('/study check\r');await until(lambda:'Preflight passed' in app.log.text,8)
            inp.send_text('/study run\r');await until(lambda:app.controller.store is not None,8)
            await until(lambda:not app.controller.running and not app._live,25)
            assert app.controller.store.meta('study/pinned')['title']==plan.title
            inp.send_text('/study report\r');await asyncio.sleep(.2)
            assert app.controller.store.info()['status'] in ('complete','paused')
            app.app.exit();await task
        finally:
            if not task.done():app.app.exit();await task


def test_seal_draft_is_exclusive_and_never_changes_existing_hash(study_fixture,tmp_path):
    from aarsa.study import seal_draft
    root,home,cfg,plan=study_fixture
    d=plan.model_dump(mode='json');d.pop('source_inventory');d['documents'][0].pop('sha256')
    for o in d['obligations']:
        for a in o['specification']+o['implementation']:a.pop('sha256')
    draft=tmp_path/'draft.json';draft.write_text(json.dumps(d));sealed=tmp_path/'sealed.json'
    seal_draft(root,home,cfg,draft,sealed);assert load_plan(sealed)==plan
    with pytest.raises(FileExistsError):seal_draft(root,home,cfg,draft,sealed)
    draft.write_text(sealed.read_text());(root/'SPEC.md').write_text('changed')
    with pytest.raises(ValueError,match='existing hash differs'):seal_draft(root,home,cfg,draft,tmp_path/'another.json')


def test_scope_inventory_prevents_unanchored_file_drift(study_fixture):
    root,home,cfg,plan=study_fixture
    (root/'Other.sol').write_text('contract Other {}\n')
    d=plan.model_dump(mode='json');d['scope']=['.']
    from aarsa.study_schema import StudyPlan
    with pytest.raises(ValueError,match='source inventory'):
        preflight(root,home,attach_plan(cfg,StudyPlan.model_validate(d)))
