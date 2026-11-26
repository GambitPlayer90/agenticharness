"""Managed local EVM experiments with durable manifests, raw evidence and replay.
The adapter classifies tool observations conservatively; absence of a failing test
is not proof. No remote execution, live transaction submission, or oracle claim.
"""
from __future__ import annotations
import asyncio,json,time,uuid,stat,os,math
from dataclasses import dataclass
from pathlib import Path
from .store import digest,dumps
from .workspace import ignored

ADAPTERS={
 'foundry':('forge','test'),'foundry_build':('forge','build'),
 'medusa':('medusa','fuzz'),'echidna':('echidna',),
 'echidna-test':('echidna-test',),'halmos':('halmos',),
 'hevm':('hevm',),'smtchecker':('solc',),'z3':('z3',),
 'slither':('slither',),'wake':('wake',),'aderyn':('aderyn',),
 'semgrep':('semgrep',),'mythril':('myth',),'ityfuzz':('ityfuzz',),
 'hardhat':('hardhat','test'),
}

@dataclass(frozen=True)
class HostReplayToken:
    """Unforgeable through JSON/native tool arguments; issued by replay.py only."""
    replay_of: str
    environment: dict
    effective_configuration: dict

def manifest(runner,paths):
    result={};total=0
    if not isinstance(paths,list) or len(paths)>32:raise ValueError('artifact paths must be bounded string array')
    for name in paths:
        if not isinstance(name,str):raise ValueError('artifact path must be string')
        # Generated output roots excluded from source manifests are deliberately
        # accessible here only for bounded artifact capture, not edits.
        rel=Path(name)
        if rel.is_absolute() or '..' in rel.parts or not rel.parts or ignored(rel,[x for x in runner.cfg.ignore if x not in ('./out','./cache','./artifacts','./.aarsa-lab')]):raise ValueError('unsafe artifact path')
        p=runner.root/rel
        if any((runner.root/Path(*rel.parts[:i])).is_symlink() for i in range(1,len(rel.parts)+1)):raise ValueError('symlink artifact path')
        if not p.exists():continue
        files=[p] if p.is_file() else sorted(p.rglob('*')) if p.is_dir() else []
        for f in files:
            if f.is_symlink() or not f.is_file() or any(a.is_symlink() for a in f.parents if a.is_relative_to(runner.root)):continue
            relative=f.relative_to(runner.root).as_posix()
            if ignored(Path(relative),[x for x in runner.cfg.ignore if x not in ('./out','./cache','./artifacts','./.aarsa-lab')]):continue
            if relative in result:continue
            if len(result)>=512:raise ValueError('artifact count exceeds 512')
            size=f.stat().st_size
            if size>runner.cfg.max_build_info_bytes or total+size>runner.cfg.max_build_info_total:raise ValueError('artifact capture exceeds byte budget')
            fd=os.open(f,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            with os.fdopen(fd,'rb') as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):continue
                data=stream.read(size+1)
            if len(data)!=size:raise ValueError('artifact changed during capture')
            result[relative]={'sha':runner.store.put(data),'bytes':size};total+=size
    return result

def interpret(tool,record):
    if record.get('timed_out'):return 'timeout'
    if record.get('truncated'):return 'incomplete_output'
    text=record.get('stdout','')+'\n'+record.get('stderr','');code=record.get('exit_code')
    # For Foundry JSON, actual test status is explicit. A bare exit=0 is only
    # a completed process. Empty matching test filters are not successes.
    if tool=='foundry':
        try:
            obj=json.loads(record.get('stdout',''));tests=[t for suite in obj.values() if isinstance(suite,dict) for t in suite.get('test_results',{}).values() if isinstance(t,dict)]
            statuses=[str(t.get('status','')).lower() for t in tests]
            if any(s=='failure' for s in statuses):return 'counterexample_candidate'
            if tests and all(s=='success' for s in statuses) and code==0:return 'tests_passed_observed'
            if not tests:return 'no_test_results'
        except (ValueError,TypeError,AttributeError):pass
    if tool in ('echidna','echidna-test'):
        try:
            obj=json.loads(record.get('stdout',''));tests=obj.get('tests',[])
            if isinstance(tests,list) and all(isinstance(t,dict) for t in tests):
                checked=[t for t in tests if t.get('testType') in ('property','assertion')]
                if any(t.get('status')=='solved' and isinstance(t.get('transactions'),list) for t in checked):return 'counterexample_candidate'
                if checked and len(checked)==len(tests) and all(t.get('status')=='passed' for t in checked) and obj.get('success') is True and code==0:return 'tests_passed_observed'
                if any(t.get('status')=='error' for t in tests):return 'tool_test_error'
                if not checked:return 'no_property_test_results'
                return 'incomplete_test_results'
        except (ValueError,TypeError,AttributeError):pass
    if tool=='z3' and code==0 and record.get('stdout','').strip() in ('sat','unsat','unknown'):return 'solver_'+record['stdout'].strip()
    return 'completed_uninterpreted' if code==0 else 'nonzero_uninterpreted'

def production_integrity(runner):
    # Existing production source cannot be silently modified during a finding
    # validation campaign. Tests in conventional test directories may change.
    failures=[]
    for name,entry in runner.workspace.baseline().items():
        p=Path(name)
        if p.suffix not in ('.sol','.vy','.yul') or p.parts[0] in ('test','tests') or p.name.endswith('.t.sol'):continue
        try:
            f=runner.path(name)
            if not f.is_file() or digest(f.read_bytes())!=entry['sha']:failures.append(name)
        except (ValueError,OSError,RuntimeError):failures.append(name)
    return failures

async def campaign(runner,args):
    args=dict(args);host_replay=args.pop('_host_replay',None)
    if host_replay is not None and not isinstance(host_replay,HostReplayToken):raise ValueError('invalid host replay authority')
    op=args.get('op','run');store=runner.store
    if op not in ('list','inspect','diagnose','catalog'):runner.runtime.guard()
    key='v6/campaigns/'+runner.worker;rows=store.meta(key,[])
    from .campaign_lifecycle import plan,restore,result_details
    if any(k.startswith('_') for k in args):raise ValueError('internal campaign parameters cannot be supplied directly')
    if op=='list':return {'campaigns':rows[-100:],'plans':store.meta('v61/plans/'+runner.worker,[])[-100:]}
    if op=='prepare':
        if runner.read_only or runner.cfg.execution=='disabled':raise PermissionError('campaign preparation disabled')
        return plan(runner,args)
    if op=='run_plan':
        entry=next((r for r in store.meta('v61/plans/'+runner.worker,[]) if r['id']==args.get('id')),None)
        if not entry:raise ValueError('unknown plan in this trajectory')
        if entry['state']!=runner.workspace.state_hash(runner.root):raise ValueError('project/harness changed since plan preparation')
        args={k:entry[k] for k in ('tool','arguments','cwd','artifacts','timeout','property')}|{'plan_id':entry['id'],'_managed_environment':entry.get('environment',{}),'_effective_configuration':entry.get('effective_configuration',{})};op='run'
    if op=='restore':
        if runner.read_only or runner.cfg.execution=='disabled':raise PermissionError('restore requires execution permission')
        for k,value in store.db.execute("SELECT key,value FROM metadata WHERE key LIKE 'v6/campaigns/%'"):
            row=next((r for r in json.loads(value) if r['id']==args.get('id')),None)
            if row:return restore(runner,row,args.get('which','after'))
        raise ValueError('unknown campaign')
    if op in ('inspect','diagnose'):
        row=next((r for r in rows if r['id']==args.get('id')),None)
        if not row:
            # Other trajectories are visible only through explicitly inherited
            # command evidence, never ambient sibling access.
            for _,value in store.db.execute("SELECT key,value FROM metadata WHERE key LIKE 'v6/campaigns/%'"):
                row=next((r for r in json.loads(value) if r['id']==args.get('id') and r.get('command') in runner.allowed),None)
                if row:break
        if not row:raise ValueError('unknown or unauthorized campaign')
        if op=='diagnose':
            from .campaign_lifecycle import diagnose
            return diagnose(row)
        return row
    if op=='catalog':return {'adapters':{k:list(v) for k,v in ADAPTERS.items()},'status':'availability requires discover_tools and permission','note':'Use actual tool configuration; output classifications are bounded observations.'}
    if op=='replay':
        old=next((r for r in rows if r['id']==args.get('id')),None)
        if not old or old.get('status')=='running':raise ValueError('unknown or incomplete campaign')
        if old.get('state_before')!=runner.workspace.state_hash(runner.root):raise ValueError('replay requires identical pre-execution workspace state')
        args={'tool':old['tool'],'arguments':old['arguments'],'cwd':old['cwd'],'artifacts':old['artifact_paths'],'property':old.get('property'),'replay_of':old['id'],'timeout':old.get('timeout'),'binding':old.get('binding'),'_managed_environment':old.get('environment',{}),'_effective_configuration':old.get('effective_configuration',{})}
    elif op!='run':raise ValueError('use run, replay, list, inspect, prepare, run_plan, restore or catalog')
    if host_replay is not None:
        if op!='run':raise ValueError('host replay must execute a fresh run')
        args['replay_of']=host_replay.replay_of
        args['_managed_environment']=host_replay.environment
        args['_effective_configuration']=host_replay.effective_configuration
    if runner.read_only or runner.cfg.execution=='disabled':raise PermissionError('campaigns require execution permission')
    tool=args.get('tool');base=ADAPTERS.get(tool)
    if not base:raise ValueError('unknown adapter')
    argv=args.get('arguments',[]);cwd=args.get('cwd','.');paths=args.get('artifacts',[]);prop=args.get('property')
    binding=args.get('binding')
    if binding is not None:
        if not isinstance(binding,dict) or set(binding)!={'candidate','graph_revision','baseline'} or any(not isinstance(v,str) or not v or len(v)>256 for v in binding.values()):
            raise ValueError('binding must contain bounded candidate, graph_revision and baseline strings')
    if not isinstance(argv,list) or len(argv)>90 or any(not isinstance(a,str) or len(a)>16000 for a in argv):raise ValueError('arguments must be bounded string array')
    if prop is not None and prop not in runner.allowed:raise PermissionError('property record outside current trajectory')
    if prop is not None:
        from .property_lab import _read
        _,body=_read(store,prop)
        if body.get('kind')!='property' or body.get('baseline')!=digest(dumps(runner.workspace.baseline()).encode()):raise ValueError('property must refer to a current property record')
    changed=production_integrity(runner)
    if changed:raise ValueError('production source changed: '+', '.join(changed[:10]))
    if tool=='foundry' and '--json' not in argv:argv=[*argv,'--json']
    # Validate artifact paths before running. Existing artifact hashes record
    # which corpus/results were present before the campaign.
    timeout=args.get('timeout')
    if timeout is not None and (type(timeout) not in (float,int) or not math.isfinite(timeout) or not 0<timeout<=runner.cfg.timeout):raise ValueError('timeout must be positive and within tools.timeout')
    before_artifacts=manifest(runner,paths);state=runner.workspace.state_hash(runner.root);ident=uuid.uuid4().hex
    if op=='replay' and before_artifacts!=old.get('artifact_before',{}):raise ValueError('replay requires identical declared pre-execution artifacts')
    row={'id':ident,'tool':tool,'arguments':argv,'environment':args.get('_managed_environment',{}),'effective_configuration':args.get('_effective_configuration',{}),'cwd':cwd,'artifact_paths':paths,'property':prop,'binding':binding,'status':'running','state_before':state,'artifact_before':before_artifacts,'timeout':timeout,'replay_of':args.get('replay_of'),'started':time.time(),'baseline':digest(dumps(runner.workspace.baseline()).encode()),'plan_id':args.get('plan_id')}
    rows.append(row);store.set_meta(key,rows);store.event('campaign.started',worker=runner.worker,campaign=ident,tool=tool)
    start=time.monotonic()
    try:
        version=await runner.run([base[0],'--version'],cwd)
        row['version']=version['id']
        if production_integrity(runner):raise ValueError('version probe modified production source')
        last=[0.]
        def output(stream,chunk):
            now=time.monotonic()
            if now-last[0]>=0.5:
                last[0]=now;store.event('campaign.output',worker=runner.worker,campaign=ident,stream=stream,preview=chunk[-1500:].decode(errors='replace'))
        kwargs={'timeout':timeout,'on_output':output}
        if row['environment']:kwargs['env_overrides']=row['environment']
        observed=await runner.run([*base,*argv],cwd,**kwargs)
        record=json.loads(store.get(observed['artifact']));post=production_integrity(runner)
        row.update(status='source_integrity_failed' if post else interpret(tool,record),command=observed['id'],version=version['id'],state_after=runner.workspace.state_hash(runner.root),changed_production=post,artifacts=manifest(runner,paths),elapsed=time.monotonic()-start)
        row['raw_status']={k:record.get(k) for k in ('exit_code','timed_out','truncated')}
        row['details']=result_details(tool,record,row['artifacts'],store,runner.root)
        if not post and row['status'] not in ('timeout','incomplete_output'):
            from .campaign_lifecycle import classify_details
            row['status']=classify_details(tool,row['status'],row['details'],record)
        row['limitation']='Tool observation only; counterexample, test coverage, specification and applicability require independent adjudication.'
    except asyncio.CancelledError:row.update(status='interrupted',elapsed=time.monotonic()-start);raise
    except Exception as exc:row.update(status='error',error=f'{type(exc).__name__}: {str(exc)[:300]}',elapsed=time.monotonic()-start)
    finally:
        store.set_meta(key,rows);store.event('campaign.finished',worker=runner.worker,campaign=ident,status=row['status'],tool=tool)
    return row
