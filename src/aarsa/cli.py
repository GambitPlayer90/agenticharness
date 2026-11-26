from __future__ import annotations
import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from rich.console import Console
from . import __version__
from .config import Config, PRESETS, load_config, with_mode
from .engine import Engine,default_home,new_session,open_session
from .session import inspect,branch_session,export_session
from .workspace import Workspace
from .benchmark import MODES

console=Console(stderr=True)

def parser():
    p=argparse.ArgumentParser(prog="aarsa",description="Adaptive Agentic Recursive Self-Aggregation")
    p.add_argument("--version", action="version", version=f"AARSA {__version__}")
    p.add_argument("--config",type=Path); p.add_argument("--home",type=Path,default=default_home()); p.add_argument("--workspace",type=Path,help="authorize a project directory; default TUI detects project root"); p.add_argument("--model"); p.add_argument("--demo",action="store_true",help="offline deterministic fixture (not an LLM)")
    p.add_argument("--provider",choices=["openai","responses","anthropic","codex","opencode","local_prefix","demo"],help="provider API dialect (openai also supports compatible gateways)")
    p.add_argument("--base-url",help="custom API root, including /v1 if required")
    p.add_argument("--key-env","--api-key-env",dest="key_env",help="environment variable containing the API key (not the key itself)")
    p.add_argument("--effort",help="provider-specific reasoning effort")
    p.add_argument("--token-field",choices=["auto","max_tokens","max_completion_tokens"])
    p.add_argument("--tool-protocol",choices=["auto","native","structured"],help="native OpenAI tools or structured compatibility protocol")
    p.add_argument("--auto",action="store_true",help="unattended allowlisted commands inside a Bubblewrap-isolated checkout (requires bwrap)")
    p.add_argument("--no-web",action="store_true",help="disable built-in web fetching and search; inference still uses configured provider")
    p.add_argument("--tokenizer",help="bytes or tiktoken:<encoding>")
    p.add_argument("--context-window",type=int,help="explicit provider context window")
    p.add_argument("--domain", "--cartridge", dest="cartridge",help="trusted installed domain module (security enables local source research)")
    p.add_argument("--policy",choices=["classic","bayesian","hybrid","contextual","contextual_v8","contextual_v81","contextual_v9"],help="computation allocation policy (experimental Bayesian/hybrid/contextual)")
    p.add_argument("--local-tools",action="store_true",help="explicitly authorize trusted, UNSANDBOXED local shell and installed development tools in the candidate checkout")
    p.add_argument("--review-scope",action="append",default=[],help="exact workspace-relative source file or directory; repeat for scoped review reporting")
    p.add_argument("--study-plan",type=Path,help="load a human-authored, hash-pinned read-only study plan")
    p.add_argument("--skill",action="append",default=[],help="enable an installed skill by name or ID for this invocation")
    p.add_argument("--prompt-api-key",action="store_true",help="read the primary provider API key without echo for this process; never save it")
    sub=p.add_subparsers(dest="command")
    run=sub.add_parser("run",help="headless task execution"); run.add_argument("task"); run.add_argument("--mode",choices=PRESETS); run.add_argument("--max-generations",type=int); run.add_argument("--output-format",choices=["json","text"],default="text"); run.add_argument("--non-interactive",action="store_true"); run.add_argument("--quiet",action="store_true")
    ask=sub.add_parser("ask",help="headless unified primary agent");ask.add_argument("task");ask.add_argument("--output-format",choices=["json","text"],default="text");ask.add_argument("--quiet",action="store_true")
    sub.add_parser("tui",help="interactive low-latency terminal interface")
    sub.add_parser("textual",help="legacy alias for the maintained terminal frontend")
    sk=sub.add_parser("skills",help="discover local SKILL.md packages"); sk.add_argument("query",nargs="?",default="")
    sub.add_parser("chat",help="inline Rich terminal fallback")
    s=sub.add_parser("sessions"); s.add_argument("--json",action="store_true")
    r=sub.add_parser("resume"); r.add_argument("session"); r.add_argument("--output-format",choices=["json","text"],default="text")
    i=sub.add_parser("inspect"); i.add_argument("session"); i.add_argument("kind",choices=["status","events","evidence","artifact","agents","genealogy","hypotheses","stats","candidate","diff","result","skills","verification","worker_detail","research","properties","protocol","experiments","findings","semantics","jobs","compute","coverage","archive","calibration","review_v8","study","approvals"]); i.add_argument("id",nargs="?")
    ap=sub.add_parser("approve",help="Resolve a pending interactive tool approval from another terminal");ap.add_argument("session");ap.add_argument("approval");ap.add_argument("decision",choices=["once","session","deny"])
    adj=sub.add_parser("adjudicate",help="Record a user-adjudicated adaptive outcome; never a model tool")
    adj.add_argument("session");adj.add_argument("candidate");adj.add_argument("verdict",choices=["success","failure","unknown"]);adj.add_argument("--reason",required=True);adj.add_argument("--evidence",action="append",default=[]);adj.add_argument("--root-cause",action="append",default=[]);adj.add_argument("--dataset",help="Opt-in numerical transfer dataset")
    b=sub.add_parser("branch"); b.add_argument("session"); b.add_argument("instruction")
    e=sub.add_parser("export"); e.add_argument("session"); e.add_argument("path",type=Path)
    a=sub.add_parser("apply"); a.add_argument("session"); a.add_argument("--candidate"); a.add_argument("--yes",action="store_true")
    bm=sub.add_parser("benchmark"); bm.add_argument("manifest",type=Path); bm.add_argument("--modes",nargs="+",choices=MODES,default=["direct","best_of","sequential","rsa","adaptive"]); bm.add_argument("--repeats",type=int,default=1); bm.add_argument("--budget-scales",type=float,nargs="+",default=[1.0]); bm.add_argument("--output",type=Path)
    br=sub.add_parser("benchmark-report",help="analyze saved benchmark rows without inference");br.add_argument("input",type=Path);br.add_argument("--reference",default="contextual_v9");br.add_argument("--output",type=Path)
    ve=sub.add_parser("verify-export",help="verify integrity of a portable session archive");ve.add_argument("path",type=Path)
    ss=sub.add_parser("study-seal",help="seal hashes in a human-authored draft without inference");ss.add_argument("draft",type=Path);ss.add_argument("output",type=Path)
    sub.add_parser("study-check",help="validate plan, pinned anchors and local workspace without inference")
    st=sub.add_parser("study-run",help="run the exact research question in the approved study plan");st.add_argument("--output-format",choices=["json","text"],default="text");st.add_argument("--quiet",action="store_true")
    sa=sub.add_parser("study-assess",help="record a manual study-obligation judgment");sa.add_argument("session");sa.add_argument("obligation");sa.add_argument("verdict",choices=["consistent","inconsistent","undetermined"]);sa.add_argument("--reason",required=True);sa.add_argument("--evidence",action="append",default=[])
    sub.add_parser("doctor",help="check local dependencies and configuration")
    return p

def config_from(args):
    cfg=load_config(args.config)
    overrides={k:v for k,v in {"model":args.model,"kind":args.provider,"base_url":args.base_url,"key_env":args.key_env,"reasoning_effort":args.effort,"token_field":args.token_field,"tokenizer":args.tokenizer,"context_window":args.context_window,"tool_protocol":args.tool_protocol}.items() if v is not None}
    if overrides:
        d=cfg.model_dump(); d["provider"].update(overrides); cfg=Config.model_validate(d)
    if getattr(args,"mode",None): cfg=with_mode(cfg,args.mode)
    if getattr(args,"max_generations",None) is not None:
        d=cfg.model_dump(); d["rsa"]["generations"]=args.max_generations; d["rsa"]["min_generations"]=min(d["rsa"]["min_generations"],args.max_generations); cfg=Config.model_validate(d)
    if args.skill:
        data=cfg.model_dump();data["skills"]["active"]=list(dict.fromkeys(data["skills"]["active"]+args.skill));cfg=Config.model_validate(data)
    if getattr(args,'cartridge',None) or getattr(args,'review_scope',None):
        d=cfg.model_dump()
        if args.cartridge:d['cartridge']=args.cartridge
        if args.review_scope:
            d['security']['review_scope']=args.review_scope
            if not args.cartridge:d['cartridge']='security'
        cfg=Config.model_validate(d)
    if getattr(args,"policy",None):
        d=cfg.model_dump();d["policy"]["kind"]=args.policy;cfg=Config.model_validate(d)
    if getattr(args,"local_tools",False):
        if args.auto:raise ValueError("choose --local-tools (trusted) or --auto (isolated), not both")
        from .toolchain import LOCAL_COMMANDS
        d=cfg.model_dump();d["tools"].update(execution="trusted",allowed_commands=list(dict.fromkeys([*d["tools"]["allowed_commands"],*LOCAL_COMMANDS])))
        cfg=Config.model_validate(d)
        console.print("Trusted local tools enabled: shell commands are NOT sandboxed. Use only authorized projects.",markup=False)
    if args.auto or args.no_web:
        d=cfg.model_dump()
        if args.auto:
            d['tools'].update(execution='bubblewrap',allowed_commands=list(dict.fromkeys([*d['tools']['allowed_commands'],'bash','python3','git','rg','grep','find','make','forge','solc'])))
        if args.no_web:d['tools'].update(web_enabled=False,web_fetch_enabled=False,web_search_provider='disabled',web_search_url='')
        cfg=Config.model_validate(d)
    if args.demo:
        from .config import offline_config
        cfg=offline_config(cfg)
    if getattr(args,'study_plan',None):
        if args.auto or args.local_tools:raise ValueError('study plan cannot be combined with command permissions')
        from .study import attach_plan,load_plan
        cfg=attach_plan(cfg,load_plan(args.study_plan))
    return cfg

def prompt_key(config):
    import getpass
    if not sys.stdin.isatty(): raise ValueError("--prompt-api-key requires an interactive terminal; use the configured environment variable for automation")
    key=getpass.getpass(f"API key ({config.provider.key_env}): ")
    if not key: raise ValueError("empty API key")
    os.environ[config.provider.key_env]=key

async def report_run(store,quiet=False):
    engine=Engine(store); task=asyncio.create_task(engine.run()); seq=0
    try:
        while not task.done():
            if not quiet:
                for event in store.events(seq):
                    seq=event["seq"]; k=event["kind"]; d=event["data"]
                    if k in ("generation.started","controller.decision","worker.finished","verification.finished","tool.started","tool.finished","primary.handoff","policy.dispatch","campaign.started","campaign.finished","security.scale_observed"):
                        console.print(f"[{k}] {json.dumps(d,ensure_ascii=False)}",markup=False,highlight=False)
            await asyncio.sleep(.1)
        return await task
    finally:
        if not task.done():
            task.cancel(); await asyncio.gather(task,return_exceptions=True)

def result_output(result,fmt,store=None):
    if fmt=="json": print(result.model_dump_json(indent=2))
    else:
        print(result.answer); print(f"\nSession: {result.session}\nStop: {result.stop_reason}\nGenerations: {result.generations}\nUsage: {result.usage}")
        if result.diagnostics.get("property_progress") is not None:
            from .result_report import report_details
            print("\n"+report_details(result,store))
        else:
            for note in result.limitations: print("- "+note)

def main(argv=None):
    args=parser().parse_args(argv); args.home=args.home.expanduser().resolve(); command=args.command or "tui"
    try:
        if args.workspace is None:
            if command in ('tui','textual','chat'):
                from .workspace import discover_project
                args.workspace=discover_project(Path.cwd()) or Path.home()
            else:args.workspace=Path.cwd()
        if command=="benchmark-report":
            from .evaluation_v81 import analyze
            from .evaluation_readiness import assess
            rows=json.loads(args.input.read_text())["rows"];value=analyze(rows,args.reference);value["evidence_readiness"]=assess(rows)
            body=json.dumps(value,indent=2)
            if args.output:args.output.write_text(body+"\n")
            print(body);return 0
        if command=="verify-export":
            from .export_integrity import verify
            print(json.dumps(verify(args.path),indent=2));return 0
        if command=="approve":
            from .approvals import resolve_path
            print(json.dumps(resolve_path(args.home/args.session,args.approval,args.decision),indent=2));return 0
        if command in ("inspect","export","apply","resume","branch","adjudicate","study-assess"):
            store=open_session(args.home,args.session)
            try:
                if command=="inspect":
                    value=inspect(store,args.kind,args.id); print(value if isinstance(value,str) else json.dumps(value,indent=2,ensure_ascii=False))
                elif command=="study-assess":
                    from .study import assess
                    with store.lock():row=assess(store,args.obligation,args.verdict,args.reason,args.evidence)
                    print(json.dumps(row,indent=2))
                elif command=="adjudicate":
                    from .calibration import adjudicate
                    with store.lock():row=adjudicate(store,args.candidate,args.verdict,args.reason,args.evidence,args.root_cause,args.dataset)
                    print(json.dumps(row,indent=2))
                elif command=="export": print(export_session(store,args.path))
                elif command=="resume":
                    if args.demo and not store.info()["config"].get("offline"):raise ValueError("Offline demo cannot resume a non-offline session.")
                    if args.prompt_api_key: prompt_key(Config.model_validate(store.info()["config"]))
                    result_output(asyncio.run(report_run(store,args.output_format=="json")),args.output_format,store)
                elif command=="branch":
                    from .config import offline_config
                    child=branch_session(args.home,store,args.instruction,offline_config(Config.model_validate(store.info()["config"])) if args.demo else None); print(child.path.name); child.close()
                elif command=="apply":
                    info=store.info(); c=store.candidate(args.candidate or (info.get("result") or {}).get("selected") or ""); workspace=Workspace(store,Config.model_validate(info["config"]).tools)
                    if not c.changes: raise ValueError("candidate has no changes")
                    print(workspace.diff(c.changes)); print(f"Target: {info['root']}")
                    if not args.yes:
                        if not sys.stdin.isatty() or input("Apply the selected changes to the original workspace? [y/N] ").lower()!="y": return 1
                    with store.lock(): workspace.apply(Path(info["root"]),c.changes); store.event("workspace.applied",candidate=c.id)
                    print("Applied after baseline conflict checks.")
            finally: store.close()
            return 0
        if command=="sessions":
            items=[]
            for d in sorted(args.home.glob("*"),key=lambda x:x.stat().st_mtime,reverse=True):
                if not (d/"session.sqlite").is_file(): continue
                try:
                    s=open_session(args.home,d.name)
                    try: i=s.info(); items.append({k:i[k] for k in ("id","task","status","created")})
                    finally: s.close()
                except (ValueError, OSError): continue
            if args.json: print(json.dumps(items,indent=2))
            else:
                for i in items: print(f"{i['id']} {i['status']:20} {i['task'][:90]}")
            return 0
        cfg=config_from(args)
        if command in ("tui","textual","chat","doctor","ask") and not cfg.offline and not cfg.provider.model and not any((args.provider,args.base_url,args.key_env,args.model,os.getenv("AARSA_PROVIDER"),os.getenv("AARSA_BASE_URL"),os.getenv("AARSA_KEY_ENV"))):
            from .profiles import Profiles
            cfg=Profiles(args.home).restore(cfg)
        if args.tool_protocol:cfg.provider.tool_protocol=args.tool_protocol
        if args.prompt_api_key: prompt_key(cfg)
        if command=="study-seal":
            from .study import seal_draft
            print(json.dumps(seal_draft(args.workspace,args.home,cfg,args.draft,args.output),indent=2));return 0
        if command=="study-check":
            from .study import preflight
            print(json.dumps(preflight(args.workspace,args.home,cfg),indent=2));return 0
        if command=="doctor":
            import importlib.util,shutil
            from .toolchain import discover_tools
            print(json.dumps({"python":sys.version,"model":cfg.provider.model,"provider":cfg.provider.kind,"base_url":cfg.provider.base_url,"key_env":cfg.provider.key_env,"key_present":bool(os.getenv(cfg.provider.key_env)),"textual":importlib.util.find_spec("textual") is not None,"bubblewrap":shutil.which("bwrap"),"codex":shutil.which("codex"),"opencode":shutil.which("opencode"),"execution":cfg.tools.execution,"policy":cfg.policy.kind,"domain":cfg.cartridge,"tools":discover_tools(cfg.tools)},indent=2)); return 0
        if command=="skills":
            from .skills import discover,listing
            print(listing(discover(cfg.skills.roots),cfg.skills.active,args.query));return 0
        if command not in ("tui", "textual", "chat"):
            cfg.validate_runtime()
        if command in ("run","ask","study-run"):
            if command=='study-run':
                if cfg.study is None:raise ValueError('study-run requires --study-plan')
                args.task=cfg.study.research_question
            if command=='ask':
                from .routing import unified_config
                cfg=unified_config(cfg)
            store=new_session(args.home,args.task,cfg,args.workspace,execution='unified' if command=='ask' else 'investigation')
            try:
                console.print(f"Session: {store.path.name}",markup=False); result=asyncio.run(report_run(store,args.quiet or args.output_format=="json")); result_output(result,args.output_format,store)
                if command=="ask" and store.meta("execution")=="unified":
                    return 0 if store.info()["status"]=="complete" else 2
                return 0 if result.selected else 2
            finally: store.close()
        if command=="benchmark":
            from .benchmark import benchmark
            result=asyncio.run(benchmark(args.manifest,args.home,cfg,args.modes,args.repeats,args.budget_scales)); text=json.dumps(result,indent=2)
            if args.output: args.output.write_text(text+"\n")
            print(text); return 0
        if command in ("tui","textual"):
            from .terminal import TerminalApp
            TerminalApp(args.home,args.workspace.resolve(),cfg).run();return 0
        from .chat import chat
        asyncio.run(chat(args.home,args.workspace.resolve(),cfg)); return 0
    except KeyboardInterrupt: console.print("Interrupted. Resume the session using aarsa resume SESSION.",markup=False); return 130
    except Exception as e: console.print(f"{type(e).__name__}: {e}",markup=False,highlight=False); return 1

if __name__=="__main__": raise SystemExit(main())
