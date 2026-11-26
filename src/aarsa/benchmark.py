"""Equal-ceiling, blind comparisons and ablations, using a withheld post-selection oracle."""
from __future__ import annotations
import asyncio
import random
import json
import shutil
import tempfile
import time
from pathlib import Path
from .config import Config, with_mode, PRESETS
from .engine import Engine,new_session
from .workspace import Workspace, scan
from .tools import ToolRunner
from .budget import Budget
from .store import digest

ABLATIONS={
    "no_archive": {"rsa":{"archive":False}},
    "no_scouts": {"scouts":False},
    "no_interventions": {"interventions":False},
    "no_diversity": {"rsa":{"diversity":False,"blind":0}},
    "fixed_compute": {"rsa":{"adaptive":False}},
    "no_review": {"verify":{"enabled":False}},
}
TEXT_MODES={"text_rsa":"rsa","text_direct":"direct","text_parallel":"best_of","text_sequential":"sequential"}
SHARED_MODES={"agentic_rsa_shared":"rsa","best_of_shared":"best_of","sequential_shared":"sequential"}
MODES=[*PRESETS,*ABLATIONS,*TEXT_MODES,*SHARED_MODES,"pipelined","classic","bayesian","hybrid","contextual","contextual_v8","contextual_v81","contextual_v9"]

def strategy(config,mode):
    if mode in ("classic","bayesian","hybrid","contextual","contextual_v8","contextual_v81","contextual_v9"):
        data=with_mode(config,"adaptive").model_dump();data["rsa"]["schedule"]="generational";data["policy"]["kind"]=mode
        return Config.model_validate(data)
    # Baseline modes must not accidentally inherit the experimental policy.
    data=config.model_dump();data["policy"]["kind"]="classic";config=Config.model_validate(data)
    if mode=="pipelined":
        data=config.model_dump();data["rsa"].update(adaptive=False,schedule="pipelined");data["mode"]="adaptive";return Config.model_validate(data)
    if mode in TEXT_MODES:
        base=TEXT_MODES[mode];data=with_mode(config,base).model_dump();data['text_baseline']=base
        data['verify']['enabled']=False;data['verify']['decisive_oracle']=False;data['selection']['comparative']=False;data['skills']['active']=[]
        data['rsa']['adaptive']=False;data['rsa']['schedule']='generational';data['rsa']['archive']=False;data['rsa']['diversity']=False
        return Config.model_validate(data)
    if mode in SHARED_MODES:
        data=with_mode(config,SHARED_MODES[mode]).model_dump();data['selection']['compare_baselines']=True;data['selection']['comparative']=True
        return Config.model_validate(data)
    if mode=="adaptive":
        data=config.model_dump(); data["mode"]="adaptive"; return Config.model_validate(data)
    if mode not in ABLATIONS: return with_mode(config,mode)
    data=config.model_dump(); data["mode"]="adaptive"
    for k,v in ABLATIONS[mode].items():
        if isinstance(v,dict): data[k].update(v)
        else: data[k]=v
    return Config.model_validate(data)

async def grade(store,config,selected,oracle_dir,argv):
    """The evaluator is only mounted after selection. No feedback reaches rollouts.
    The grader itself is trusted user code. Trusted execution mode is NOT isolation.
    """
    start=time.monotonic(); workspace=Workspace(store,config.tools); c=store.candidate(selected) if selected else None
    if not c: return {"pass":False,"error":"no selected candidate","seconds":0}
    with tempfile.TemporaryDirectory(prefix="grade-",dir=store.path) as tmp:
        root=Path(tmp)/"checkout"; grader=Path(tmp)/"oracle"; workspace.checkout(root)
        if c.changes: workspace.apply(root,c.changes)
        # Copy regular files only, not symlinks or secrets. No hidden grader in baseline.
        files=scan(oracle_dir,config.tools); grader.mkdir()
        for name,raw in files.items():
            p=grader/name; p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(raw); p.chmod((oracle_dir/name).stat().st_mode&0o777)
        # Graders may evaluate the selected textual answer as well as the
        # candidate checkout. The answer is mounted only after final selection.
        answer_path=grader/'__aarsa_answer.txt'
        if answer_path.exists():raise ValueError('reserved grader filename __aarsa_answer.txt')
        answer_path.write_text(c.answer,encoding='utf-8')
        before={n:digest(b) for n,b in files.items()}|{'__aarsa_answer.txt':digest(answer_path.read_bytes())}
        # Independent grader wall-clock allowance; no model calls and no change to
        # candidate selection. Report its duration separately from inference budget.
        from .config import BudgetConfig
        import types
        budget=types.SimpleNamespace(remaining=lambda:max(0.,config.tools.timeout-(time.monotonic()-start)))
        runner=ToolRunner(store,workspace,root,"hidden-grader",budget)
        try:
            e=await runner.run(argv,grader=grader); meta=e["meta"]
            intact=before=={n:digest(b) for n,b in scan(grader,config.tools).items()}
            passed=meta["exit_code"]==0 and not meta["timed_out"] and not meta["truncated"] and intact
            result={"pass":passed,"evidence":e["id"],"grader_integrity":intact,"exit_code":meta["exit_code"]}
        except Exception as exc: result={"pass":False,"error":f"{type(exc).__name__}: {exc}"}
    return result|{"seconds":time.monotonic()-start}

def grader_identity(oracle, cfg, argv, roots):
    files=scan(oracle,cfg.tools)
    return digest(json.dumps({'argv':argv,'root_causes':roots,'files':{k:{'sha':digest(v),'mode':(oracle/k).stat().st_mode&0o777} for k,v in files.items()}},sort_keys=True).encode())


async def benchmark(manifest:Path,home:Path,config:Config,modes:list[str],repeats:int=1,budget_scales:list[float]|None=None):
    data=json.loads(manifest.read_text()); tasks=data["tasks"]; rows=[]
    if not tasks or repeats<1 or not modes or len(set(modes))!=len(modes): raise ValueError("empty benchmark, duplicate modes or invalid repeats")
    if len({t["id"] for t in tasks})!=len(tasks): raise ValueError("task IDs must be unique")
    scales=budget_scales or [1.0]
    if len(set(scales))!=len(scales) or any(not 0<x<=10 for x in scales): raise ValueError("budget scales must be distinct and in (0,10]")
    if config.tools.execution=="disabled": raise ValueError("benchmark requires explicit command execution permission for grader")
    for task in tasks:
        root=(manifest.parent/task["workspace"]).resolve(); g=task.get("grader")
        if not isinstance(g,dict): raise ValueError("each task needs a withheld grader: {directory, argv}")
        oracle=(manifest.parent/g["directory"]).resolve(); argv=g["argv"]
        if not oracle.is_dir() or oracle.is_relative_to(root) or root.is_relative_to(oracle): raise ValueError("grader and workspace must be separate directories")
        if not argv or not isinstance(argv,list) or argv[0] not in config.tools.allowed_commands: raise ValueError("grader command must be explicitly allowlisted")
        # Pin grader content identity for descriptive comparisons. The grader
        # remains inaccessible to workers and is only invoked after selection.
        from .evaluation_v8 import environment_id
        grader_id = grader_identity(oracle,config,argv,g.get('expected_root_causes'))
        source_id = None
        for scale in scales:
            for repeat in range(repeats):
                # Paired seeds and a deterministic shuffle reduce order bias.
                ordered=list(modes); random.Random(config.rsa.seed+repeat).shuffle(ordered)
                for mode in ordered:
                    cfg=strategy(config,mode); values=cfg.model_dump(); values["rsa"]["seed"]=config.rsa.seed+repeat
                    for name in ("calls","tokens","seconds","dollars"):
                        v=values["budget"][name]
                        if v is not None: values["budget"][name]=max(1,int(v*scale)) if name in ("calls","tokens") else v*scale
                    values["policy"]["transfer_dataset"]=None
                    values["verify"]["checks"]=task.get("public_checks",config.verify.checks); values["verify"]["decisive_oracle"]=False
                    cfg=Config.model_validate(values)
                    store=new_session(home,task["prompt"],cfg,root)
                    env_id = None
                    try:
                        if grader_identity(oracle,config,argv,g.get("expected_root_causes"))!=grader_id:raise ValueError("withheld grader changed")
                        baseline=store.meta("baseline")
                        # Compiler inputs are part of the trial identity.
                        pinned={"baseline":baseline,"generated":store.meta("generated_inputs",{}).get("artifacts",{})}
                        pinned_skills=store.meta("skills",[])
                        from .store import dumps
                        snapshot=digest(dumps([baseline,pinned["generated"]]).encode())
                        if source_id is None:source_id=snapshot
                        if source_id!=snapshot:raise ValueError("benchmark source or build inputs changed")
                        env_id = environment_id(cfg, [baseline,pinned["generated"],cfg.verify.checks,pinned_skills], grader_id)
                        result=await Engine(store).run()
                        if grader_identity(oracle,config,argv,g.get("expected_root_causes"))!=grader_id:raise ValueError("withheld grader changed before grading")
                        if 'expected_root_causes' in g:
                            from .security_benchmark import grade_security
                            graded=await grade_security(store,cfg,result,oracle,argv,g['expected_root_causes'])
                        else:
                            graded=await grade(store,cfg,result.selected,oracle,argv)
                        if grader_identity(oracle,config,argv,g.get("expected_root_causes"))!=grader_id:raise ValueError("withheld grader changed during grading")
                        rows.append({"task":task["id"],"mode":mode,"scale":scale,"repeat":repeat,"seed":cfg.rsa.seed,"session":result.session,"environment_id":env_id,"pass":graded["pass"],"grade":graded,"selected":result.selected,"stop":result.stop_reason,"generations":result.generations,"config":cfg.model_dump(),"elapsed_seconds":store.meta("elapsed",0),**result.usage})
                    except asyncio.CancelledError: raise
                    except Exception as exc:
                        rows.append({"task":task["id"],"mode":mode,"scale":scale,"repeat":repeat,"seed":cfg.rsa.seed,"session":store.path.name,"environment_id":env_id,"pass":False,"grade":{"error":type(exc).__name__},"selected":None,"stop":"error","generations":store.info()["checkpoint"]["generation"],"config":cfg.model_dump(),"elapsed_seconds":store.meta("elapsed",0),**store.usage()})
                    finally: store.close()
    summary={}
    for mode in modes:
        r=[x for x in rows if x["mode"]==mode]; n=len(r); summary[mode]={"tasks":n,"passes":sum(x["pass"] for x in r),"pass_rate":sum(x["pass"] for x in r)/n,"mean_tokens":sum(x["tokens"] for x in r)/n,"mean_calls":sum(x["calls"] for x in r)/n,"mean_estimated_dollars":sum(x["estimated_dollars"] for x in r)/n}
        security=[x['grade']['security'] for x in r if 'security' in x.get('grade',{})]
        if security:
            summary[mode]['security']={'evaluated_runs':len(security),'expected_roots':sum(x['root_causes_expected'] for x in security),'found_roots':sum(x['root_causes_found'] for x in security),'reported_claims':sum(x['reported_claims'] for x in security),'accepted_claims':sum(x['accepted_claims'] for x in security),'rejected_claims':sum(x['rejected_claims'] for x in security),'unresolved_claims':sum(x['unresolved_claims'] for x in security),'mean_root_cause_recall':(sum(x['root_cause_recall'] for x in security if x['root_cause_recall'] is not None)/sum(x['root_cause_recall'] is not None for x in security)) if any(x['root_cause_recall'] is not None for x in security) else None}
    by_budget={}
    for scale in scales:
        by_budget[str(scale)]={}
        for mode in modes:
            r=[x for x in rows if x["mode"]==mode and x["scale"]==scale]; n=len(r)
            by_budget[str(scale)][mode]={"runs":n,"pass_rate":sum(x["pass"] for x in r)/n,"mean_tokens":sum(x["tokens"] for x in r)/n,"mean_calls":sum(x["calls"] for x in r)/n,"mean_elapsed_seconds":sum(x["elapsed_seconds"] for x in r)/n}
    # Observed-compute matching is descriptive, not randomized causal proof.
    # Report only paired adaptive comparisons within 10% of realized tokens.
    matched={}
    if 'adaptive' in modes:
        anchors={(r['task'],r['scale'],r['repeat']):r for r in rows if r['mode']=='adaptive'}
        for mode in modes:
            if mode=='adaptive':continue
            pairs=[]
            for row in rows:
                if row['mode']!=mode:continue
                other=anchors.get((row['task'],row['scale'],row['repeat']))
                if other and row['tokens']>0 and other['tokens']>0 and not row.get('estimated_calls') and not other.get('estimated_calls') and abs(row['tokens']-other['tokens'])/max(row['tokens'],other['tokens'])<=.10:
                    pairs.append((row,other))
            matched[mode]={'pairs':len(pairs),'baseline_passes':sum(a['pass'] for a,b in pairs),'adaptive_passes':sum(b['pass'] for a,b in pairs),'adaptive_only_wins':sum(b['pass'] and not a['pass'] for a,b in pairs),'baseline_only_wins':sum(a['pass'] and not b['pass'] for a,b in pairs)}
    from .evaluation_v8 import paired_security
    from .evaluation_v81 import analyze
    from .evaluation_readiness import assess
    result={"evidence_readiness":assess(rows),"v81_assigned_budget":analyze(rows),"v8_security_pairs":paired_security(rows),"realized_token_matches_10pct":matched,"by_budget":by_budget,"method":"Equal maximum inference budgets within each sweep tier, not equal realized compute. Matched rows require reported usage and realized token totals within 10%; unmatched rows remain visible. Text RSA draws uniformly from final population; shared variants use the same comparison policy. Hidden oracle runs only after selection, with separate grader wall time. Use bubblewrap for withheld tests; trusted mode is not secure isolation. Do not place hidden tests in workspace or prompt.","rows":rows,"summary":summary}
    if 'contextual_v9' in modes:result['v9_assigned_budget']=analyze(rows,'contextual_v9')
    return result
