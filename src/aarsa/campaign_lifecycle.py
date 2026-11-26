"""Tool-specific local campaign plans and conservative result normalization.

The plan is declarative; the investigator supplies the actual test/specification.
Never infer validity from a fuzzer or solver exit code alone.
"""
from __future__ import annotations
import json
import re
import uuid
from pathlib import Path
from .store import digest,dumps
from .workspace import atomic_write

LAB_ROOT='.aarsa-lab'


def bounded_int(value,name,lo,hi):
    if type(value) is not int or not lo<=value<=hi:raise ValueError(f'{name} must be integer in [{lo},{hi}]')
    return value


def plan(runner,args):
    tool=args.get('tool');cwd=args.get('cwd','.')
    if cwd!='.':raise ValueError('managed campaign plans use project-root cwd; raw experiment supports other directories')
    if tool not in ('foundry','medusa','echidna','echidna-test','halmos','slither'):raise ValueError('no specialized plan for this tool; use raw experiment')
    if any(p==LAB_ROOT or p.startswith(LAB_ROOT+'/') for p in runner.workspace.baseline()):raise ValueError('reserved artifact path overlaps baseline')
    ident=uuid.uuid4().hex;root=f'{LAB_ROOT}/{ident}';corpus=root+'/corpus'
    # Never accept arbitrary path-like flags as structured plan fields.
    target=args.get('target');contract=args.get('contract');match=args.get('match')
    if target is not None and (not isinstance(target,str) or not runner.path(target).exists() or target.startswith('-')):raise ValueError('target must be an existing relative path')
    if contract is not None and (not isinstance(contract,str) or not re.fullmatch(r'[A-Za-z_$][A-Za-z0-9_$]*',contract)):raise ValueError('invalid contract name')
    if match is not None and (not isinstance(match,str) or len(match)>512 or match.startswith('-')):raise ValueError('invalid match pattern')
    runs=bounded_int(args.get('runs',10000),'runs',1,100_000_000)
    invariant_runs=bounded_int(args.get('invariant_runs',runs),'invariant_runs',1,100_000_000)
    depth=bounded_int(args.get('sequence_length',32),'sequence_length',1,10000)
    workers=bounded_int(args.get('workers',1),'workers',1,64)
    seed=bounded_int(args.get('seed',int(ident[:15],16)),'seed',0,2**63-1)
    shrink=bounded_int(args.get('shrink_limit',5000),'shrink_limit',0,10_000_000)
    requested=args.get('timeout',runner.cfg.timeout)
    from .managed_runtime import _timeout
    _timeout(runner,requested)
    seconds=max(1,int(requested*.85))
    env={};effective={}
    if tool=='foundry':
        argv=['--json','--fuzz-runs',str(runs),'--fuzz-seed',hex(seed),'--threads',str(workers)]
        env={'FOUNDRY_INVARIANT_RUNS':str(invariant_runs),'FOUNDRY_INVARIANT_DEPTH':str(depth),'FOUNDRY_INVARIANT_SHRINK_RUN_LIMIT':str(shrink)}
        effective={'fuzz_runs':runs,'invariant_runs':invariant_runs,'invariant_depth':depth,'threads':workers,'fuzz_seed':hex(seed),'invariant_shrink_run_limit':shrink}
        if match:argv+=['--match-test',match]
        if contract:argv+=['--match-contract',contract]
        if target:argv+=['--match-path',target]
    elif tool in ('echidna','echidna-test'):
        if target is None:raise ValueError('Echidna requires local test target')
        mode=args.get('test_mode','property')
        if mode not in ('property','assertion','optimization','exploration','overflow'):raise ValueError('invalid Echidna mode')
        argv=[target,'--format','json','--test-mode',mode,'--test-limit',str(runs),'--seq-len',str(depth),'--seed',str(seed),'--workers',str(workers),'--timeout',str(seconds),'--shrink-limit',str(shrink),'--corpus-dir',corpus]
        effective={'test_limit':runs,'sequence_length':depth,'workers':workers,'seed':seed,'shrink_limit':shrink,'timeout':seconds,'mode':mode}
        if contract:argv+=['--contract',contract]
        if args.get('config'):
            config=runner.path(args['config'])
            if not config.is_file():raise ValueError('config missing')
            argv+=['--config',args['config']]
    elif tool=='medusa':
        # Existing compilation/deployment config is required; do not silently
        # invent a project-specific crytic-compile configuration.
        config=args.get('config','medusa.json')
        if not runner.path(config).is_file():raise ValueError('Medusa requires an existing project configuration')
        argv=['--config',config,'--workers',str(workers),'--timeout',str(seconds),'--test-limit',str(runs),'--seq-len',str(depth),'--corpus-dir',corpus,'--no-color']
        effective={'transaction_limit':runs,'sequence_length':depth,'workers':workers,'timeout':seconds,'corpus':corpus}
        if contract:argv+=['--target-contracts',contract]
        if target:argv+=['--compilation-target',target]
    elif tool=='slither':
        if target is None:target='.'
        argv=[target,'--json',root+'/slither.json']
        effective={'target':target,'format':'slither-json'}
    else:
        # Halmos emits a structured artifact on supported releases; parser
        # checks its schema and records unknown for unrecognized versions.
        argv=['--json-output',root+'/halmos.json']
        if contract:argv+=['--contract',contract]
        if match:argv+=['--match-test',match]
        effective={'json_output':root+'/halmos.json','contract':contract,'match':match}
    # Create only the reserved generated directory; no production edits.
    p=runner.root/LAB_ROOT
    if p.is_symlink() or p.exists() and not p.is_dir():raise ValueError('unsafe lab root')
    (runner.root/root).mkdir(parents=True,exist_ok=False)
    row={'id':ident,'tool':tool,'arguments':argv,'environment':env,'effective_configuration':effective,'cwd':cwd,'artifacts':[root], 'timeout':requested,'property':args.get('property'),'seed':seed if tool in ('foundry','echidna','echidna-test') else None,'runs':runs,'sequence_length':depth,'workers':workers,'shrink_limit':shrink,'root':root,'baseline':digest(dumps(runner.workspace.baseline()).encode()),'state':runner.workspace.state_hash(runner.root),'limitations':['Tool-specific flags must be supported by the installed version.','Seed is not a determinism guarantee, especially with concurrent workers.','Foundry/Echidna configure shrink limits; other tools use native defaults/config.', 'Effective configuration records transmitted flags and environment, not an attestation that project-level or inline overrides cannot change behavior.']}
    row['requested_configuration']={'runs':runs,'invariant_runs':invariant_runs,'sequence_length':depth,'workers':workers,'seed':seed,'shrink_limit':shrink}
    row['unapplied_parameters']={'foundry':[], 'medusa':['invariant_runs','seed','shrink_limit'], 'echidna':['invariant_runs'], 'echidna-test':['invariant_runs'], 'halmos':['runs','invariant_runs','sequence_length','workers','seed','shrink_limit'], 'slither':['runs','invariant_runs','sequence_length','workers','seed','shrink_limit']}[tool]
    key='v61/plans/'+runner.worker;rows=runner.store.meta(key,[]);rows.append(row);runner.store.set_meta(key,rows)
    runner.store.event('campaign.plan',worker=runner.worker,plan=ident,tool=tool)
    return row


def lcov_summary(data,root):
    """LCOV totals from explicit DA/BRDA entries. Merge duplicate records."""
    entries={};current=None
    for line in data.splitlines():
        if line.startswith('SF:'):
            source=line[3:];p=Path(source)
            if p.is_absolute():
                try:source=p.relative_to(root).as_posix()
                except ValueError:source='external:'+p.name
            elif '..' in p.parts:source='unresolved:'+p.name
            current=entries.setdefault(source,{'lines':{},'branches':{}})
        elif current is not None and line.startswith(('DA:','BRDA:')):
            try:
                if line.startswith('DA:'):
                    num,count,*_=line[3:].split(',');key=str(int(num));n=int(count);bucket=current['lines']
                else:
                    num,block,branch,count=line[5:].split(',');key=','.join((num,block,branch));n=0 if count=='-' else int(count);bucket=current['branches']
                if n>=0:bucket[key]=max(bucket.get(key,0),n)
            except ValueError:continue
    return [{'source':source,'lines_hit':sum(v>0 for v in data['lines'].values()),'lines_found':len(data['lines']),'branches_hit':sum(v>0 for v in data['branches'].values()),'branches_found':len(data['branches'])} for source,data in sorted(entries.items())]


def result_details(tool,record,artifacts,store,root):
    result={'tests':[],'coverage':[],'corpus':[],'counterexamples':[],'complete_output':not(record.get('truncated') or record.get('timed_out'))}
    # Never treat incomplete stdout as a successful or exhaustive campaign.
    try:obj=json.loads(record.get('stdout','')) if result['complete_output'] else None
    except (ValueError,TypeError):obj=None
    if tool=='foundry' and isinstance(obj,dict):
        for name,suite in obj.items():
            if not isinstance(suite,dict):continue
            for test,t in (suite.get('test_results') or {}).items():
                if not isinstance(t,dict):continue
                row={'suite':name,'name':test,'status':t.get('status'),'reason':t.get('reason'),'kind':t.get('kind')}
                result['tests'].append(row)
                if t.get('counterexample') is not None:result['counterexamples'].append({'name':test,'artifact':store.put(dumps(t['counterexample']).encode()),'format':'foundry-json'})
    elif tool in ('echidna','echidna-test') and isinstance(obj,dict) and isinstance(obj.get('tests'),list):
        result['seed']=obj.get('seed');result['campaign_success']=obj.get('success');result['campaign_error']=obj.get('error')
        for t in obj['tests']:
            if not isinstance(t,dict):continue
            result['tests'].append({k:t.get(k) for k in ('contract','name','status','testType','error')})
            if t.get('status')=='solved' and isinstance(t.get('transactions'),list):result['counterexamples'].append({'name':t.get('name'),'artifact':store.put(dumps(t['transactions']).encode()),'format':'echidna-json'})
    if tool=='medusa' and result['complete_output']:
        result['tests'].extend(medusa_results(record.get('stdout','')+'\n'+record.get('stderr','')))
    for path,entry in artifacts.items():
        parts=Path(path).parts;lower=path.lower()
        if lower.endswith(('.lcov','lcov.info')):
            try:result['coverage'].extend(lcov_summary(store.get(entry['sha']).decode(),root))
            except (ValueError,UnicodeError):pass
        if any(x.lower() in ('corpus','reproducers','coverage','test_results') for x in parts) and lower.endswith(('.json','.txt')):result['corpus'].append({'path':path,**entry})
        if 'reproducers' in parts and lower.endswith('.json'):result['counterexamples'].append({'name':path,'artifact':entry['sha'],'format':'tool-native-reproducer'})
        if tool=='halmos' and lower.endswith('halmos.json'):
            try:
                raw=json.loads(store.get(entry['sha']));tests=raw.get('test_results')
                if isinstance(tests,dict):
                    for suite,items in tests.items():
                        if isinstance(items,list):
                            for t in items:
                                if isinstance(t,dict) and isinstance(t.get('name'),str) and type(t.get('exitcode')) is int:
                                    status={0:'passed_bounded',1:'counterexample',2:'timeout',3:'stuck',4:'revert_all',5:'exception'}.get(t['exitcode'],'unknown')
                                    row={'suite':suite,'name':t['name'],'exitcode':t['exitcode'],'num_models':t.get('num_models'),'num_paths':t.get('num_paths'),'num_bounded_loops':t.get('num_bounded_loops'),'status':status}
                                    result['tests'].append(row)
                                    if status=='counterexample' and isinstance(t.get('models'),list) and t['models']:
                                        result['counterexamples'].append({'name':t['name'],'artifact':store.put(dumps(t['models']).encode()),'format':'halmos-models'})
            except (ValueError,TypeError,AttributeError):pass
    result['static_observations']=[]
    if tool in ('slither','wake') and result['complete_output']:
        from .static_observations import parse_static
        for path,entry in artifacts.items():
            if path.lower().endswith(('.json','.sarif')):
                try:result['static_observations'].extend(parse_static(tool,json.loads(store.get(entry['sha'])),root))
                except (ValueError,TypeError,AttributeError,KeyError):continue
        result['static_observations']=result['static_observations'][:512]
    result['tests']=result['tests'][:512];result['coverage']=result['coverage'][:512];result['counterexamples']=result['counterexamples'][:512]
    result['limitations']='Coverage is tool-reported, not property completeness. Counterexamples require reproduction and independent specification review.'
    return result


def restore(runner,row,which='after'):
    if which not in ('before','after'):raise ValueError('which must be before or after')
    if row.get('command') not in runner.allowed:raise PermissionError('campaign evidence outside trajectory')
    if row.get('baseline')!=digest(dumps(runner.workspace.baseline()).encode()):raise ValueError('baseline mismatch')
    if row.get('state_before')!=runner.workspace.state_hash(runner.root):raise ValueError('restore requires identical project/harness state')
    paths=row.get('artifact_paths',[]);files=row.get('artifact_before' if which=='before' else 'artifacts',{})
    if not paths or any(not isinstance(p,str) or not re.fullmatch(r'\.aarsa-lab/[a-f0-9]{32}',p) for p in paths):raise ValueError('restore only supports managed lab directories')
    staged=[]
    for name,item in files.items():
        p=Path(name)
        if p.is_absolute() or '..' in p.parts or not any(p.is_relative_to(Path(x)) for x in paths):raise ValueError('unsafe stored artifact')
        dest=runner.root/p
        if any((runner.root/Path(*p.parts[:i])).is_symlink() for i in range(1,len(p.parts)+1)):raise ValueError('symlink restore path')
        raw=runner.store.get(item['sha'])
        if len(raw)!=item['bytes']:raise ValueError('artifact size mismatch')
        if dest.exists() and (not dest.is_file() or digest(dest.read_bytes())!=item['sha']):raise ValueError('restore conflict: '+name)
        staged.append((dest,raw))
    # Preflight complete before writing; no silent overwrite or deletion.
    for dest,raw in staged:
        if not dest.exists():atomic_write(dest,raw,0o600)
    return {'restored':len(staged),'campaign':row['id'],'which':which,'note':'Exact captured files only. Extra files are not deleted; replay checks the complete declared manifest.'}


def medusa_results(text):
    """Recognize explicit per-test terminal markers; unknown formats remain unknown.

    Never interpret an arbitrary failure word, panic, or nonzero exit as a
    property counterexample. No claim of exhaustive Medusa schema support.
    """
    text=re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]','',text)
    rows=[]
    for line in text.splitlines():
        m=re.fullmatch(r'\s*(?:\[(PASSED|FAILED)\]|(PASSED|FAILED):)\s+((?:Property|Assertion)\s+test(?:ing)?\s*[: ]\s*[^\r\n]{1,500})\s*',line,re.I)
        if m:rows.append({'name':m.group(3),'status':(m.group(1) or m.group(2)).lower(),'format':'medusa-explicit-test-marker'})
    return rows[:512]


def classify_details(tool, previous, details, record):
    if not details.get('complete_output'):
        return previous
    tests=details.get('tests',[])
    if tool=='halmos':
        if any(t.get('status')=='counterexample' for t in tests):return 'counterexample_candidate'
        if tests and all(t.get('status')=='passed_bounded' for t in tests) and record.get('exit_code')==0:return 'symbolic_tests_passed_bounded'
        if tests:return 'incomplete_symbolic_results'
    if tool=='medusa':
        if any(t.get('status')=='failed' for t in tests):return 'counterexample_candidate'
        # Console rows need not cover every configured property. Do not claim pass.
        if tests:return 'property_results_observed'
    if tool in ('slither','wake') and details.get('static_observations'):
        return 'static_observations'
    return previous


def diagnose(row):
    """Conservative campaign-specific next experiment options, not automatic verdicts."""
    status=row.get('status','unknown');details=row.get('details',{});suggestions=[]
    if status=='counterexample_candidate':
        suggestions += ['Inspect and independently reproduce the concrete counterexample in a fresh checkout.', 'Check the claimed property specification, initial state and negative control; do not infer a vulnerability from test failure.']
    elif status in ('timeout','incomplete_output','incomplete_symbolic_results','incomplete_test_results','nonzero_uninterpreted','tool_test_error','no_test_results','no_property_test_results','error'):
        suggestions += ['Inspect raw output and confirm compilation, matching filters, and executed property count.', 'Use a smaller, discriminating local experiment or correct the harness before extending the run.']
    elif status=='static_observations':
        suggestions += ['Read the source-mapped locations and their callers/consumers; validate each detector hint against the protocol specification.']
    else:
        suggestions += ['Review the property and handler assumptions; passing or incomplete observations do not establish safety.', 'Consider independent negative controls, alternative initial states or a narrower property.']
    gaps=[r for r in details.get('coverage',[]) if r.get('branches_hit',0)<r.get('branches_found',0) or r.get('lines_hit',0)<r.get('lines_found',0)]
    if gaps:suggestions.append('Inspect the reported uncovered regions and determine whether they are relevant and reachable; coverage is not completeness.')
    return {'campaign':row['id'],'tool':row['tool'],'status':status,'effective_configuration':row.get('effective_configuration',{}),'coverage_gaps':gaps[:32],'counterexamples':details.get('counterexamples',[])[:16],'suggestions':suggestions,'note':'No automatic re-execution or parameter escalation; choose and record a new controlled plan.'}
