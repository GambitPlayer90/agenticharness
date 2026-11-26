"""Regression cases derived from the V1.1 backend audit, plus V2 contracts."""
from __future__ import annotations
import asyncio
import json
from pathlib import Path
import random
import pytest
from aarsa.config import Config, ProviderConfig, RSAConfig, BudgetConfig, ToolConfig, VerifyConfig, SelectionConfig
from aarsa.engine import Engine,new_session
from aarsa.budget import Budget,BudgetExhausted
from aarsa.workspace import Workspace,WorkspaceError
from aarsa.providers import DemoProvider,Completion,HTTPProvider,TransientProviderError,call
from aarsa.schema import Candidate,Hypothesis,Review,Action
from aarsa.population import progress,similarity,archive_update
from aarsa.evolution import eligible,merge_hypotheses,claim_id,memory_index
from aarsa.selection import select
from aarsa.verification import Verifier
from aarsa.context import compile_prompt,REVIEW_SYSTEM
from aarsa.tools import ToolRunner
from aarsa.cartridges import load_cartridge
from aarsa.benchmark import strategy,benchmark
from aarsa.scheduler import plan_worker
from aarsa.store import digest

def c(id,slot=0,**kwargs):return Candidate(id=id,generation=1,slot=slot,parents=[],blind=False,status='complete',**kwargs)

@pytest.fixture
def setup(tmp_path):
    root=tmp_path/'project';root.mkdir();(root/'sample.txt').write_text('a=1\nb=2\n');(root/'check.py').write_text('raise SystemExit(1)\n')
    cfg=Config(provider=ProviderConfig(kind='demo',model='fixture'),rsa=RSAConfig(population=3,parents=2,blind=0,generations=2,min_generations=1,max_population=3,adaptive=False),budget=BudgetConfig(calls=100,tokens=2_000_000,seconds=30,output_tokens=1024),verify=VerifyConfig(adversarial=False))
    return root,tmp_path/'home',cfg

@pytest.mark.asyncio
async def test_provenance_cross_checkout_and_command(setup,tmp_path):
    root,home,cfg=setup;cfg.tools=ToolConfig(execution='trusted',allowed_commands=['python3']);s=new_session(home,'task',cfg,root)
    try:
        w=Workspace(s,cfg.tools);p=tmp_path/'parent';w.checkout(p);(p/'sample.txt').write_text('a=10\nb=2\n');b=Budget(s,cfg.budget);runner=ToolRunner(s,w,p,'parent',b)
        e=await runner.action(Action(name='read',args={'path':'sample.txt','start':1,'end':1}));run=await runner.run(['python3','-c','from pathlib import Path; assert Path("sample.txt").read_text().startswith("a=10")'])
        verifier=Verifier(s,w,b,cfg,DemoProvider(cfg.provider),load_cartridge('general'))
        parent=c('parent',changes=w.changes(p),answer='changed',hypotheses=[Hypothesis(claim='a=10',status='supported',evidence=[e['id'],run['id']])],evidence=[e['id'],run['id']])
        bad=parent.model_copy(update={'id':'bad','changes':None});r=await verifier.review(bad,'task');assert r.integrity_status=='pass' and r.replay_status=='pass' and r.applicability_status=='fail';assert not eligible(bad,r)
        good=await verifier.review(parent,'task');assert good.applicability_status=='pass';assert e['id'] not in good.historical_evidence
        assert run['meta']['state_before']!=w.state_hash(root)
    finally:s.close()

@pytest.mark.asyncio
async def test_search_and_listing_not_current_after_change(setup,tmp_path):
    root,home,cfg=setup;s=new_session(home,'task',cfg,root)
    try:
        w=Workspace(s,cfg.tools);p=tmp_path/'parent';w.checkout(p);b=Budget(s,cfg.budget);runner=ToolRunner(s,w,p,'parent',b)
        search=await runner.action(Action(name='search',args={'query':'missing'}));listing=await runner.action(Action(name='list'));(p/'new.txt').write_text('missing')
        x=c('x',changes=w.changes(p),hypotheses=[Hypothesis(claim='nothing found',status='supported',evidence=[search['id'],listing['id']])],evidence=[search['id'],listing['id']]);r=await Verifier(s,w,b,cfg,DemoProvider(cfg.provider),load_cartridge('general')).review(x,'task');assert r.applicability_status=='fail'
    finally:s.close()

@pytest.mark.asyncio
async def test_oracle_mutation_blocked(setup,tmp_path):
    root,home,cfg=setup;cfg.tools=ToolConfig(execution='trusted',allowed_commands=['python3']);cfg.verify=VerifyConfig(checks=[['python3','check.py']],adversarial=False,decisive_oracle=True);s=new_session(home,'task',cfg,root)
    try:
        w=Workspace(s,cfg.tools);p=tmp_path/'worker';w.checkout(p);(p/'check.py').write_text('raise SystemExit(0)\n')
        v=Verifier(s,w,Budget(s,cfg.budget),cfg,DemoProvider(cfg.provider),load_cartridge('general'))
        assert (await v.review(c('a'),'task')).oracle_status=='fail'
        rev=await v.review(c('b',changes=w.changes(p)),'task');assert rev.oracle_status=='fail' and not rev.oracle_pass and rev.checks[0]['protected_input_failure']
    finally:s.close()

@pytest.mark.asyncio
async def test_oracle_external_pinned_and_separate_checks(setup,tmp_path):
    root,home,cfg=setup;oracle=tmp_path/'oracle';oracle.mkdir();(oracle/'verify.py').write_text('from pathlib import Path\nimport sys\nassert Path(sys.argv[1],"sample.txt").read_text().startswith("a=1")\n');cfg.tools=ToolConfig(execution='trusted',allowed_commands=['python3']);cfg.verify=VerifyConfig(adversarial=False,oracle_directory=str(oracle),checks=[['python3','{grader}/verify.py','{workspace}'],['python3','-c','from pathlib import Path; assert not Path("test-output").exists(); Path("test-output").write_text("ok")'],['python3','-c','from pathlib import Path; assert not Path("test-output").exists()']]);s=new_session(home,'task',cfg,root)
    try:
        (oracle/'verify.py').write_text('raise SystemExit(1)')
        w=Workspace(s,cfg.tools);r=await Verifier(s,w,Budget(s,cfg.budget),cfg,DemoProvider(cfg.provider),load_cartridge('general')).review(c('a'),'task');assert r.oracle_pass and r.oracle_protected;assert 'verify.py' not in w.baseline()
    finally:s.close()

@pytest.mark.asyncio
async def test_failed_parents_quarantined(setup,monkeypatch):
    root,home,cfg=setup;cfg.verify.finalists=3;cfg.selection.comparative=False
    import aarsa.engine as eng
    class FakeVerifier(Verifier):
        async def review(self,c,task,**kw):return Review(candidate=c.id,integrity_status='pass',applicability_status='pass',replay_status='pass',oracle_status='fail' if c.generation==1 else 'not_configured')
    monkeypatch.setattr(eng,'Verifier',FakeVerifier);s=new_session(home,'task',cfg,root)
    try:
        result=await Engine(s).run();failed={r.candidate for r in result.reviews if r.oracle_status=='fail'};children=[x for x in s.candidates() if x.generation==2]
        assert len(failed)==3 and len(children)==3 and all(not set(x.parents)&failed and x.blind for x in children)
        assert not set(s.info()['checkpoint']['archive'])&failed
    finally:s.close()

@pytest.mark.asyncio
async def test_correct_candidate_not_discarded_by_shortlist(setup):
    root,home,cfg=setup;cfg.verify.enabled=False;cfg.selection.finalists=2;s=new_session(home,'task',cfg,root)
    class Judge(DemoProvider):
        async def complete(self,system,prompt,max_tokens,timeout):
            obj=json.loads(prompt);win='A' if obj['A']['candidate']['id']=='good' else 'B' if obj['B']['candidate']['id']=='good' else 'tie';return Completion(json.dumps({'winner':win,'reason':'fixture'}),10,10)
    class V:workspace=Workspace(s,cfg.tools)
    try:
        pool=[c(f'bad{i}',i,answer=f'bad {i}',hypotheses=[Hypothesis(claim=f'unsupported {i}',status='supported',evidence=['fake'])]) for i in range(5)]+[c('good',5,answer='true')]
        winner,_,audit=await select(pool,{},V(),Judge(cfg.provider),Budget(s,cfg.budget),cfg,'task',s);assert winner.id=='good' and audit['coverage_complete'];assert all(audit['played'].values())
    finally:s.close()

@pytest.mark.asyncio
async def test_tight_budget_group_screen_coverage(setup):
    root,home,cfg=setup;cfg.verify.enabled=False;cfg.budget.calls=8;cfg.selection.finalists=1;s=new_session(home,'task',cfg,root)
    class Judge(DemoProvider):
        async def complete(self,system,prompt,max_tokens,timeout):
            o=json.loads(prompt)
            if o['role']=='screen':return Completion(json.dumps({'ranking':sorted([x['candidate']['id'] for x in o['candidates']],key=lambda x:x=='good',reverse=True),'reason':'fixture'}),10,10)
            return Completion(json.dumps({'winner':'A' if o['A']['candidate']['id']=='good' else 'B' if o['B']['candidate']['id']=='good' else 'tie','reason':'fixture'}),10,10)
    class V:workspace=Workspace(s,cfg.tools)
    try:
        pool=[c(f'bad{i}',i,answer=f'bad {i}') for i in range(11)]+[c('good',11,answer='correct')]
        winner,_,audit=await select(pool,{},V(),Judge(cfg.provider),Budget(s,cfg.budget),cfg,'task',s);assert winner.id=='good' and audit['coverage_complete'];assert len(audit['screenings'])==2;assert s.usage()['calls']<=8
    finally:s.close()

@pytest.mark.asyncio
async def test_incomplete_coverage_explicit(setup):
    root,home,cfg=setup;cfg.verify.enabled=False;cfg.budget.calls=1;s=new_session(home,'task',cfg,root)
    class V:workspace=Workspace(s,cfg.tools)
    try:
        _,_,audit=await select([c(str(i),i,answer=str(i)) for i in range(8)],{},V(),DemoProvider(cfg.provider),Budget(s,cfg.budget),cfg,'task',s);assert not audit['coverage_complete'] and len(audit['unjudged'])==8 and audit['provisional']
    finally:s.close()

def test_self_verdict_changes_no_credit_and_negation(setup):
    root,home,cfg=setup;s=new_session(home,'task',cfg,root)
    try:
        e=s.observe('w','source','sample',b'x');h=Hypothesis(claim='a is safe',status='open',evidence=[e.id]);x=c('x',hypotheses=[h],evidence=[e.id]);a=progress([x],{},s,[]);x.hypotheses[0].status='supported';b=progress([x],{},s,a['clusters']);x.hypotheses[0].status='refuted';x.hypotheses[0].counterevidence=[e.id];z=progress([x],{},s,b['clusters']);assert b['score']==z['score']==0 and b['resolved']==z['resolved']==0;assert similarity('withdrawal is safe','withdrawal is not safe')==0
    finally:s.close()

@pytest.mark.asyncio
async def test_answer_only_progress_and_ledger(setup):
    root,home,cfg=setup;cfg.rsa=RSAConfig(population=3,parents=2,blind=1,generations=4,min_generations=1,max_population=3,adaptive=True);cfg.verify.enabled=False;cfg.selection.comparative=False
    class Improving(DemoProvider):
        async def complete(self,system,prompt,max_tokens,timeout):
            o=json.loads(prompt);return Completion(json.dumps({'answer':f'answer {o["generation"]}','done':True}),10,10)
    s=new_session(home,'task',cfg,root)
    try:r=await Engine(s,lambda p,r:Improving(p)).run();assert r.generations==4
    finally:s.close()
    h=Hypothesis(claim='minority insight');other=Hypothesis(claim='second insight');items=merge_hypotheses([h],[other],set());assert {x.id for x in items}=={claim_id(h.claim),claim_id(other.claim)}

def test_priority_aware_eviction():
    obs=[{'id':'ref','kind':'source','preview':'x'*2000,'priority':10},{'id':'unrelated','kind':'listing','preview':'y'*2000,'priority':0}];p,_=compile_prompt({'task':'verify','role':'review'},obs,3200,3200,REVIEW_SYSTEM);a,b=json.loads(p)['observations'];assert 'preview' in a and 'preview' not in b

def test_three_way_merge_and_conflict_atomic_preflight(setup,tmp_path):
    root,home,cfg=setup;s=new_session(home,'task',cfg,root)
    try:
        w=Workspace(s,cfg.tools);a=tmp_path/'a';b=tmp_path/'b';child=tmp_path/'child';conflict=tmp_path/'conflict'
        for x in (a,b,child,conflict):w.checkout(x)
        (a/'sample.txt').write_text('a=10\nb=2\n');(b/'sample.txt').write_text('a=1\nb=20\n');(conflict/'sample.txt').write_text('a=99\nb=2\n');(conflict/'check.py').write_text('changed')
        w.merge(child,w.changes(a));w.merge(child,w.changes(b));assert (child/'sample.txt').read_text()=='a=10\nb=20\n'
        old=(child/'check.py').read_bytes()
        with pytest.raises(WorkspaceError):w.merge(child,w.changes(conflict))
        assert (child/'check.py').read_bytes()==old
    finally:s.close()

@pytest.mark.asyncio
async def test_worker_checkpoint_cancel_resume_without_repay(setup):
    root,home,cfg=setup;cfg.verify.enabled=False;cfg.selection.comparative=False;cfg.rsa.generations=2;seen=[]
    class Slow(DemoProvider):
        async def complete(self,system,prompt,max_tokens,timeout):
            d=json.loads(prompt);slot=int(d['worker'].split('-')[1][1:]);seen.append((d['generation'],slot))
            if slot:await asyncio.sleep(30)
            return Completion(json.dumps({'answer':'completed answer','done':True}),10,10)
    s=new_session(home,'task',cfg,root);run=asyncio.create_task(Engine(s,lambda p,r:Slow(p)).run())
    try:
        for _ in range(200):
            if s.candidates():break
            await asyncio.sleep(.01)
        run.cancel();await asyncio.gather(run,return_exceptions=True);finished=s.candidates();assert len(finished)==1 and s.info()['checkpoint']['generation']==0
        r=await Engine(s).run();assert r.selected and sum(x.generation==1 and x.slot==0 for x in s.candidates())==1
        assert any(e['kind']=='worker.recovered' for e in s.events(limit=10000))
    finally:s.close()

@pytest.mark.asyncio
async def test_agentic_review_uses_fresh_tool_observation(setup):
    root,home,cfg=setup;cfg.verify.adversarial=True;s=new_session(home,'task',cfg,root)
    class Reviewer(DemoProvider):
        async def complete(self,system,prompt,max_tokens,timeout):
            d=json.loads(prompt);obs=d['observations'];source=next((x for x in obs if x.get('kind')=='source'),None)
            if not source:return Completion(json.dumps({'actions':[{'name':'read','args':{'path':'sample.txt','start':1,'end':1}}]}),10,10)
            return Completion(json.dumps({'critique':'source supports local fact','disputed':[],'experiments':[],'claim_assessments':[{'claim':'a=1','verdict':'supported','evidence':[source['id']],'reason':'exact line'}]}),10,10)
    try:
        b=Budget(s,cfg.budget);v=Verifier(s,Workspace(s,cfg.tools),b,cfg,Reviewer(cfg.provider),load_cartridge('general'));r=await v.review(c('a',hypotheses=[Hypothesis(claim='a=1')]),'task');assert len(r.experiments_observed)==1 and r.claim_assessments[0]['verdict']=='supported';assert b.store.usage()['calls']==2
    finally:s.close()

@pytest.mark.asyncio
async def test_provider_worker_routing_and_fallback(setup):
    root,home,cfg=setup;cfg.verify.enabled=False;cfg.selection.comparative=False;cfg.worker_providers=[ProviderConfig(kind='demo',model='broken',max_attempts=1),ProviderConfig(kind='demo',model='other')];cfg.fallback_providers=[ProviderConfig(kind='demo',model='fallback')];seen=[]
    class Mock(DemoProvider):
        async def complete(self,*args):
            seen.append(self.config.model)
            if self.config.model=='broken':raise TransientProviderError('fixture')
            return await super().complete(*args)
    s=new_session(home,'task',cfg,root)
    try:r=await Engine(s,lambda p,r:Mock(p)).run();assert r.selected and {'broken','other','fallback'}<=set(seen);assert s.usage()['calls']==len(seen)
    finally:s.close()

@pytest.mark.asyncio
async def test_provider_concurrency_and_rate_limit(setup):
    root,home,cfg=setup;cfg.budget.seconds=2;s=new_session(home,'task',cfg,root);p=ProviderConfig(kind='demo',model='test',concurrency_limit=1,requests_per_minute=2);active=0;peak=0
    class Mock(DemoProvider):
        async def complete(self,*args):
            nonlocal active,peak
            active+=1;peak=max(peak,active);await asyncio.sleep(.03);active-=1;return Completion('ok',10,10)
    try:
        b=Budget(s,cfg.budget);m=Mock(p);res=await asyncio.gather(*(call(m,b,'worker','s','p') for _ in range(3)),return_exceptions=True);assert peak==1 and sum(isinstance(x,BudgetExhausted) for x in res)==1 and s.usage()['calls']==2
    finally:s.close()

def test_calibration_is_opt_in(setup):
    root,home,cfg=setup;s=new_session(home,'task',cfg,root)
    try:
        b=Budget(s,cfg.budget);p=ProviderConfig(kind='demo',model='x',tokenizer='calibrated');text='abcd'*100;before=b.estimate(p)(text)
        for _ in range(5):b.calibrate(p,text,100)
        assert b.estimate(p)(text)<before and b.estimate(p)(text)>=100
        q=p.model_copy(update={'tokenizer':'bytes'});assert b.estimate(q)(text)==before
    finally:s.close()

def test_role_budgets_and_truncation_detection(setup):
    root,home,cfg=setup;cfg.rsa=RSAConfig();cfg.budget.output_tokens=8192;cfg.budget.role_output_tokens={'worker':8192,'review':1024};plan=plan_worker(cfg,0,8,False,None,1);deep=plan_worker(cfg,3,8,False,'target',2);assert plan.output_tokens<deep.output_tokens and plan.turns<=deep.turns
    p=HTTPProvider(ProviderConfig(kind='openai',model='test'));r=p.parse_completion({'choices':[{'message':{'content':'unfinished'},'finish_reason':'length'}]});assert r.truncated;asyncio.run(p.close())

@pytest.mark.asyncio
async def test_text_rsa_no_tools_and_uniform_subsets(setup):
    root,home,cfg=setup;cfg=strategy(cfg,'text_rsa');seen=[]
    class Text(DemoProvider):
        async def complete(self,system,prompt,max_tokens,timeout):
            d=json.loads(prompt);seen.append(d);return Completion('answer '+str(len(seen)),10,10)
    s=new_session(home,'solve text',cfg,root)
    try:
        r=await Engine(s,lambda p,r:Text(p)).run();assert r.generations==2 and r.usage['calls']==6 and r.selection['method']=='uniform final population draw';assert all(d['role']=='text_baseline' for d in seen) and all(len(d['parents'])==2 for d in seen[3:]);assert not s.all_evidence()
    finally:s.close()

@pytest.mark.asyncio
async def test_pipelined_overlaps_generations(setup):
    root,home,cfg=setup;cfg.rsa.schedule='pipelined';cfg.budget.concurrency=3;cfg.verify.enabled=False;cfg.selection.comparative=False;seq=[]
    class Slow(DemoProvider):
        async def complete(self,system,prompt,max_tokens,timeout):
            d=json.loads(prompt);g=d['generation'];slot=int(d['worker'].split('-')[1][1:]);seq.append(('start',g,slot));await asyncio.sleep(.20 if g==1 and slot==2 else .005);seq.append(('end',g,slot));return Completion(json.dumps({'answer':'result','done':True}),10,10)
    s=new_session(home,'task',cfg,root)
    try:r=await Engine(s,lambda p,r:Slow(p)).run();assert r.generations==2 and seq.index(('start',2,0))<seq.index(('end',1,2));assert len(s.candidates())==6
    finally:s.close()

@pytest.mark.asyncio
async def test_oracle_protects_additions_under_pinned_directory(setup,tmp_path):
    root,home,cfg=setup;(root/'checks').mkdir();(root/'checks'/'check.py').write_text('raise SystemExit(0)\n')
    cfg.tools=ToolConfig(execution='trusted',allowed_commands=['python3']);cfg.verify=VerifyConfig(checks=[['python3','checks/check.py']],protected_paths=['checks'],adversarial=False)
    s=new_session(home,'task',cfg,root)
    try:
        w=Workspace(s,cfg.tools);p=tmp_path/'worker';w.checkout(p);(p/'checks'/'extra.py').write_text('# candidate addition\n')
        r=await Verifier(s,w,Budget(s,cfg.budget),cfg,DemoProvider(cfg.provider),load_cartridge('general')).review(c('x',changes=w.changes(p)),'task')
        assert r.oracle_status=='fail' and r.checks[0]['protected_input_failure']
    finally:s.close()

def test_discovery_memory_separates_incompatible_patches():
    h=Hypothesis(claim='a=10',status='supported',evidence=['a'])
    first=c('a',changes='patch-a',hypotheses=[h]);second=c('b',changes='patch-b',hypotheses=[h.model_copy(update={'evidence':['b']})])
    r=Review(candidate='a',integrity_status='pass',applicability_status='pass',claim_assessments=[{'claim':'a=10','verdict':'supported','evidence':['reviewed-a']}])
    memory=memory_index([first,second],{'a':r})
    assert memory['review_supported'][0]['patch']=='patch-a' and memory['review_supported'][0]['evidence']==['reviewed-a']
    assert memory['novel'][0]['patch']=='patch-b' and memory['novel'][0]['evidence']==['b']
