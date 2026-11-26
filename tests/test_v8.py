"""V8 acceptance tests. All reasoning and execution here are local fixtures."""
from __future__ import annotations
import pytest
from aarsa.config import PolicyConfig
from aarsa.contextual_policy import ContextualPolicy
from aarsa.investigation_v8 import measure, revisit_key
from aarsa.investigation_v7 import empty_ledger
from aarsa.property_lab import evaluate_relation
from aarsa.review_v8 import build_review
from aarsa.evaluation_v8 import paired_security
from aarsa.engine import new_session, Engine
from aarsa.schema import Candidate, Hypothesis, Review
from aarsa.session import inspect
from aarsa.cli import parser
from aarsa.benchmark import strategy
from test_v6 import fixture
from test_v7 import proposal, SourceFixtureProvider


def test_objective_is_effective_and_v7_control_unchanged():
    actions=[proposal('one',['a']),proposal('two',['b'])]
    head={'calls':2,'tokens':100}
    def run(kind,objective):
        p=ContextualPolicy(PolicyConfig(kind=kind,objective=objective,lookahead=2,cost_weight=0),12)
        return p.choose(actions,head,sequence=1)[1]
    assert run('contextual_v8','distinct_findings')['expected_utility'] > run('contextual_v8','first_success')['expected_utility']
    assert run('contextual','distinct_findings')['expected_utility'] == run('contextual','first_success')['expected_utility']


def test_stable_revisit_ignores_parents():
    p=proposal('question',['question'],operator='refine')
    a=p.action.model_copy(update={'parents':('new-parent',)})
    assert a.id != p.id and revisit_key(a)==revisit_key(p.action)
    cfg=PolicyConfig(kind='contextual_v8',lookahead=1,cost_weight=0)
    pol=ContextualPolicy(cfg,8)
    _,before=pol.choose([p],{'calls':1,'tokens':100},sequence=1)
    _,after=pol.choose([p],{'calls':1,'tokens':100},sequence=1,attempts={revisit_key(a):4})
    assert 0 < after['expected_utility'] < before['expected_utility']


def test_reward_limits_repeated_property_and_tool_activity():
    ledger=empty_ledger()
    base={'spans':{},'records':{},'experiments':{},'oracle':False,'evidence':[]}
    assert measure(base|{'experiments':{'one':{'tool':'fixture'}}},ledger)['score']==0
    assert measure(base|{'records':{'a':{'kind':'trace_check','property':'p'}}},ledger)['score']==.25
    assert measure(base|{'records':{'b':{'kind':'trace_check','property':'p'}}},ledger)['score']==0
    assert measure(base|{'records':{'c':{'kind':'trace_check','property':'q'}}},ledger)['score']==.25
    assert measure(base|{'oracle':True},ledger)['score']==.8
    assert measure(base|{'oracle':True},ledger)['score']==0


@pytest.mark.parametrize('op,left,right,holds', [
    ('sum_equal',['1/3','2/3'],1,True),
    ('series_equal',['0.10','2/3'],['1/10','2/3'],True),
    ('series_equal',[1,2],[1,3],False),
    ('series_le',[1,2],[2,2],True),
    ('series_ge',[1,2],[2,2],False),
    ('delta_equal',[1,3,6],[10,12,15],True),
    ('delta_equal',[1,3,6],[10,12,16],False),
])
def test_exact_relations(op,left,right,holds):
    result=evaluate_relation({'operator':op,'left':'a','right':'b'},{'a':left,'b':right})
    assert result['holds'] is holds


@pytest.mark.parametrize('op,left,right', [('delta_equal',[1],[2]),('series_equal',[1],[1,2]),('series_equal',[True],[1]),('sum_equal',[1],1.0),('series_equal',[],[])])
def test_malformed_trace_rejected(op,left,right):
    with pytest.raises(ValueError):evaluate_relation({'operator':op,'left':'a','right':'b'},{'a':left,'b':right})


async def test_v8_engine_and_archive_flag(tmp_path):
    root,home,cfg=fixture(tmp_path);cfg.cartridge='security';cfg.policy=PolicyConfig(kind='contextual_v8',max_rollouts=3,lookahead=2);cfg.budget.concurrency=1;cfg.rsa.archive=False
    (root/'README.md').write_text('Local counter example.\n')
    s=new_session(home,'Review the local fixture',cfg,root)
    try:
        result=await Engine(s,provider_factory=lambda p,r:SourceFixtureProvider(p)).run()
        progress=s.meta('v7/progress')
        assert len(progress)==3 and all(r['progress']['reward_version']==8 for r in progress)
        assert all(r['outcome']['label']=='unknown' for r in progress)
        assert s.meta('v6/archive')=={}
        assert all(k.startswith('v8:') for k in s.meta('v6/attempts'))
        assert s.info()['checkpoint']['schedule']=='v8_contextual'
        assert result.diagnostics['v8_review']['documentation_candidates']==1
        assert result.diagnostics['v8_review']['human_approved']==0
        assert inspect(s,'review_v8')['summary']==result.diagnostics['v8_review']
        assert inspect(s,'compute')['policy']['kind']=='contextual_v8'
        assert result.usage['calls'] <= cfg.budget.calls
        assert strategy(cfg,'rsa').policy.kind=='classic'
        assert strategy(cfg,'contextual_v8').policy.kind=='contextual_v8'
        assert parser().parse_args(['--policy','contextual_v8','doctor']).policy=='contextual_v8'
    finally:s.close()


def test_review_keeps_context_variants_and_invalid_refs(tmp_path):
    root,home,cfg=fixture(tmp_path);cfg.cartridge='security'
    (root/'README.md').write_text('Counter docs\n')
    s=new_session(home,'Local review',cfg,root)
    try:
        manifest=s.meta('baseline');sha=manifest['Counter.sol']['sha'];raw=s.get(sha)
        e=s.observe('a','source','Counter.sol',raw,path='Counter.sol',file_sha=sha,start=1,end=1)
        common={'generation':1,'slot':0,'parents':[],'blind':True,'status':'complete'}
        a=Candidate(id='a',**common,evidence=[e.id],hypotheses=[Hypothesis(claim='Counter increments',assumptions=['A'],evidence=[e.id])])
        b=Candidate(id='b',**common,hypotheses=[Hypothesis(claim='Counter increments',assumptions=['B'],evidence=[e.id])])
        c=Candidate(id='c',**common,hypotheses=[Hypothesis(claim='Counter increments',assumptions=['A'],status='refuted')])
        report=build_review(s,[a,b,c],{})
        assert report['summary']['hypothesis_groups']==2
        assert report['summary']['source_files_with_exact_read']==1
        assert report['summary']['documents_with_exact_read']==0
        assert {x['stage'] for x in report['hypotheses']}=={'contested_or_negative','provenance_incomplete'}
        assert all(x['human_review_required'] for x in report['hypotheses'])
        assert build_review(s,[a],{'a':Review(candidate='a',integrity_status='fail')})['summary']['hypothesis_groups']==0
    finally:s.close()


def test_pairs_are_real_model_only_and_match_environment():
    grade={'security':{'root_causes_expected':2,'root_causes_found':1,'rejected_claims':0,'unresolved_claims':1}}
    base={'task':'t','scale':1.,'repeat':0,'seed':42,'tokens':1000,'estimated_calls':0,'environment_id':'pin','grade':grade,'stop':'complete','config':{'provider':{'kind':'openai'}}}
    a=base|{'mode':'contextual_v8'};b=base|{'mode':'contextual','tokens':950}
    result=paired_security([a,b])['comparisons']['contextual']
    assert result['matched_runs']==1 and result['reference_root_total']==1
    assert paired_security([a,b|{'environment_id':'changed'}])['comparisons']['contextual']['excluded']=={'environment_mismatch':1}
    assert paired_security([a,b|{'config':{'provider':{'kind':'demo'}}}])['comparisons']['contextual']['excluded']=={'fixture_or_unknown_provider':1}
    assert paired_security([a,b|{'tokens':500}])['comparisons']['contextual']['excluded']=={'token_mismatch':1}
    assert paired_security([a,b|{'estimated_calls':1}])['comparisons']['contextual']['excluded']=={'unreported_usage':1}
    with pytest.raises(ValueError):paired_security([a,a])
