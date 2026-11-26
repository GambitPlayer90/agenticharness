"""V4 regressions on benign local sources; no real LLMs or chain access."""
import json
import pytest
from aarsa.config import Config,ProviderConfig,BudgetConfig,SecurityConfig
from aarsa.engine import Engine,new_session
from aarsa.routing import choose_route,interactive_config,audit_config,Route
from aarsa.providers import Completion
from aarsa.workspace import Workspace
from aarsa.budget import Budget
from aarsa.tools import ToolRunner
from aarsa.cartridges import load_cartridge
from aarsa.schema import Action
from aarsa.cli import config_from,parser

SOURCE='contract Counter {\n uint256 public count;\n function value() public view returns (uint256) { return count; }\n}\n'

@pytest.fixture
def setup(tmp_path):
    root=tmp_path/'project';root.mkdir();(root/'Counter.sol').write_text(SOURCE)
    (root/'foundry.toml').write_text('[profile.default]\n')
    cfg=Config(cartridge='security',provider=ProviderConfig(kind='demo',model='v4-test',base_url='https://v4-test.invalid/v1'),budget=BudgetConfig(calls=32,tokens=600000,seconds=15,output_tokens=1024))
    cfg.interactive.min_request_interval=0;cfg.verify.enabled=False;cfg.verify.adversarial=False;cfg.selection.comparative=False;cfg.interventions=False;cfg.scouts=False
    return root,tmp_path/'state',cfg

class Mock:
    def __init__(self,p,fn):self.config=p;self.fn=fn
    async def complete(self,system,prompt,max_tokens,timeout):return Completion(json.dumps(self.fn(json.loads(prompt))),30,20)
    async def close(self):pass

def runner(s,cfg,name,history=False):
    actual=Config.model_validate(s.info()['config']);ws=Workspace(s,actual.tools);p=s.path/name;ws.checkout(p)
    return ToolRunner(s,ws,p,name,Budget(s,cfg.budget),domain_tools=load_cartridge('security').tools,project_history=history)

async def query(r,op,**kw):
    out=await r.action(Action(name='research_query',args={'op':op,**kw}));assert 'error' not in out,out
    return json.loads(r.store.get(out['artifact']))

async def read(r,start=1,end=4,path='Counter.sol'):
    return await r.action(Action(name='read',args={'path':path,'start':start,'end':end}))

@pytest.mark.parametrize('msg,expected',[
    ('Find a bug in the withdrawal accounting','rsa'),('Find critical smart contract vulnerabilities in this repository','rsa'),
    ('Use Foundry to inspect this repo','agent'),('What is RSA?','conversation'),('We are going to audit a contract, ready?','conversation'),
    ('Can you take another look at H-003?','primary'),('Please continue looking for other issues','primary')])
def test_specialized_routing(msg,expected):
    assert choose_route(msg,semantic=True,project=True,history=[{'role':'user','content':'Inspect this repo'},{'role':'assistant','content':'Previous local review'}]).lane==expected

@pytest.mark.asyncio
async def test_source_free_answer_is_not_completed_audit(setup):
    root,home,cfg=setup;cfg.context.max_turns=2;cfg.rsa.min_generations=1;cfg.rsa.generations=1
    cfg=interactive_config(cfg,Route('rsa','test'));cfg.rsa.min_generations=1;cfg.rsa.generations=1
    s=new_session(home,'Audit this repo for vulnerabilities',cfg,root)
    try:
        result=await Engine(s,lambda p,r:Mock(p,lambda d:{'answer':'No problems found.','done':True})).run()
        assert 'No source-grounded audit result is established' in result.answer
        assert result.diagnostics['audit_coverage']['valid_source_reads']==0 and result.stop_reason!='primary_complete'
        assert not any(c.status=='complete' for c in s.candidates())
        assert any(e['kind']=='research.completion_blocked' for e in s.events(limit=1000))
    finally:s.close()

@pytest.mark.asyncio
async def test_source_free_done_recovers_to_read(setup):
    root,home,cfg=setup;cfg=interactive_config(cfg,Route('agent','test'));seen=[]
    def fn(d):
        seen.append(d)
        if len(seen)==1:return {'done':True,'answer':'Unsupported conclusion'}
        if len(seen)==2:return {'actions':[{'name':'read','args':{'path':'Counter.sol','start':1,'end':4}}]}
        return {'done':True,'answer':'Local source reviewed.'}
    s=new_session(home,'Audit this repo',cfg,root)
    try:
        r=await Engine(s,lambda p,x:Mock(p,fn)).run();assert r.diagnostics['audit_coverage']['fully_read_files']==1
        assert r.usage['calls']==3 and 'Unsupported conclusion' not in r.answer
        assert 'Semantic audit completeness is not established' in r.answer
    finally:s.close()

@pytest.mark.asyncio
async def test_scope_and_exact_span_accounting(setup):
    root,home,cfg=setup;(root/'test').mkdir();(root/'test'/'Fixture.sol').write_text(SOURCE);cfg.security.review_scope=['Counter.sol']
    s=new_session(home,'Audit this repo',cfg,root)
    try:
        r=runner(s,cfg,'worker');assert 'error' in await read(r,100,100)
        assert (await query(r,'coverage'))['observed_baseline_files']==0
        await read(r,1,2);await read(r,2,3);await read(r,1,2);await read(r,1,4,'test/Fixture.sol')
        result=await query(r,'coverage');assert result['source_files']==1 and result['observed_lines']==3 and result['fully_read_files']==0 and result['excluded_source_files']==1
        assert result['rows'][0]['observed_ranges']==[[1,3]]
        await read(r,4,4);assert (await query(r,'coverage'))['fully_read_files']==1
        assert [x['path'] for x in (await query(r,'scope'))['rows']]==['Counter.sol']
    finally:s.close()

@pytest.mark.parametrize('scope',['../escape','/absolute','*.sol','foo\\bar'])
def test_scope_invalid_selector(scope):
    with pytest.raises(ValueError):SecurityConfig(review_scope=[scope])

def test_unknown_scope_fails_before_inference(setup):
    root,home,cfg=setup;cfg.security.review_scope=['does-not-exist.sol']
    with pytest.raises(ValueError,match='no pinned source match'):new_session(home,'Audit',cfg,root)

@pytest.mark.asyncio
async def test_generated_build_info_is_separate_and_navigation_works(setup):
    root,home,cfg=setup;build=root/'out'/'build-info';build.mkdir(parents=True)
    ast={'nodeType':'SourceUnit','id':1,'src':f'0:{len(SOURCE)}:0','nodes':[{'nodeType':'ContractDefinition','id':2,'name':'Counter','contractKind':'contract','src':f'0:{len(SOURCE)}:0','nodes':[{'nodeType':'VariableDeclaration','id':3,'name':'count','stateVariable':True,'src':'20:6:0'},{'nodeType':'FunctionDefinition','id':4,'name':'value','visibility':'public','stateMutability':'view','src':'42:40:0','body':{'nodeType':'Identifier','id':5,'src':'80:5:0','referencedDeclaration':3}}]}]}
    record={'input':{'sources':{'Counter.sol':{'content':SOURCE}}},'output':{'sources':{'Counter.sol':{'ast':ast}}},'padding':'x'*2100000}
    (build/'unit.json').write_text(json.dumps(record));(root/'out'/'big.json').write_text('x'*2200000)
    s=new_session(home,'Audit',cfg,root)
    try:
        assert not any(x.startswith('out/') for x in s.meta('baseline'))
        assert s.meta('generated_inputs')['artifacts']['out/build-info/unit.json']['bytes']>2000000
        r=runner(s,cfg,'worker');assert not (r.root/'out').exists()
        assert (await query(r,'components'))['rows'][0]['name']=='Counter'
        state=(await query(r,'state'))['rows'][0];assert state['name']=='count'
        ep=(await query(r,'entrypoints'))['rows'][0];assert ep['visibility']=='public'
        neighbors=await query(r,'neighborhood',symbol=state['id']);assert any(x['relation']=='syntactic declaration reference' for x in neighbors['rows'])
        assert 'not a sound call graph' in ' '.join(neighbors['limitations'])
    finally:s.close()

def test_generated_folder_with_source_not_silently_excluded(setup):
    root,home,cfg=setup;(root/'out').mkdir();(root/'out'/'Local.sol').write_text(SOURCE)
    s=new_session(home,'Inspect',cfg,root)
    try:assert 'out/Local.sol' in s.meta('baseline')
    finally:s.close()

@pytest.mark.asyncio
async def test_historical_retrieval_is_scoped_and_never_current(setup):
    root,home,cfg=setup;a=new_session(home,'Inspect local source',cfg,root)
    try:
        old=await read(runner(a,cfg,'a'));ident=old['id'];prior={'session':a.path.name,'answer':'Earlier inspection','task':'Inspect local source'}
    finally:a.close()
    (root/'Counter.sol').write_text(SOURCE+'// edited\n');b=new_session(home,'Revisit source',cfg,root,last_investigation=prior)
    try:
        r=runner(b,cfg,'b',True);blind=runner(b,cfg,'blind',False)
        assert (await query(r,'history'))['rows'][0]['id']==ident
        out=await r.action(Action(name='artifact',args={'id':ident}));assert out['kind']=='project_history' and out['meta']['same_file_version'] is False
        assert (await query(r,'coverage'))['observed_baseline_files']==0
        assert 'error' in await blind.action(Action(name='artifact',args={'id':ident}))
        assert 'error' in await blind.action(Action(name='research_query',args={'op':'history'}))
        await read(r);assert (await query(r,'coverage'))['observed_baseline_files']==1
    finally:b.close()
    other=root.parent/'other';other.mkdir();(other/'Counter.sol').write_text(SOURCE)
    c=new_session(home,'Inspect other',cfg,other,last_investigation=prior)
    try:assert not c.meta('project_memory')['records']
    finally:c.close()

@pytest.mark.asyncio
async def test_lazy_primary_response_no_snapshot(setup):
    root,home,cfg=setup;(root/'big.txt').write_text('x'*2100000)
    s=new_session(home,'Could we discuss the project?',cfg,root,execution='primary')
    try:
        r=await Engine(s,lambda p,x:Mock(p,lambda d:{'route':'answer','answer':'Discussing only.'})).run()
        assert r.usage['calls']==1 and s.meta('baseline') is None and r.answer=='Discussing only.'
    finally:s.close()

@pytest.mark.asyncio
async def test_lazy_primary_inspection_never_elevates_permissions(setup):
    root,home,cfg=setup;cfg.tools.execution='trusted';cfg.tools.allowed_commands=['bash'];cfg.tools.allow_edits=True;seen=[]
    def fn(d):
        seen.append(d)
        if 'role' not in d:return {'route':'inspect','answer':'Read-only inspection.'}
        if len(seen)==2:return {'actions':[{'name':'read','args':{'path':'Counter.sol','start':1,'end':4}},{'name':'bash','args':{'command':'echo disallowed'}},{'name':'write','args':{'path':'not-created','content':'blocked'}}]}
        return {'done':True,'answer':'Inspected locally.'}
    s=new_session(home,'Take another look at the contract',cfg,root,execution='primary')
    try:
        r=await Engine(s,lambda p,x:Mock(p,fn)).run();assert r.usage['calls']==3
        assert s.meta('execution')=='investigation' and s.meta('baseline')
        assert not s.info()['config']['tools']['allow_edits'] and s.info()['config']['tools']['execution']=='disabled'
        assert not any(e.kind=='command' for e in s.all_evidence()) and not (root/'not-created').exists()
        assert not any(c.changes for c in s.candidates())
    finally:s.close()

def test_explicit_audit_config_preserves_permissions(setup):
    root,home,cfg=setup;cfg.cartridge='general';cfg.tools.allow_edits=False
    chosen=interactive_config(audit_config(cfg),Route('rsa','explicit audit'),explicit=True)
    assert chosen.cartridge=='security' and chosen.security.full_review and chosen.rsa.progressive
    assert chosen.tools==cfg.tools and cfg.cartridge=='general' and not cfg.security.full_review
    cli=config_from(parser().parse_args(['--demo','--cartridge','security','--review-scope','Counter.sol','run','Review source']))
    assert cli.offline and cli.security.review_scope==['Counter.sol']
