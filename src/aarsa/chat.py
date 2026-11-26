"""Inline conversational terminal frontend, also used as a dependency-light fallback."""
from __future__ import annotations
import asyncio
import json
import shlex
from pathlib import Path
from rich.console import Console
from .config import Config, PRESETS, with_mode
from .session import SessionController, inspect, branch_session, export_session

HELP="""/audit TASK (activate the optional security cartridge and start an authorized review) /fetch URL /web QUERY /tool-protocol auto|native|structured /help /mode MODE /model MODEL /provider KIND URL KEY_ENV MODEL /effort LEVEL /rsa N K T [BLIND] /budget CALLS TOKENS SECONDS
/agents /genealogy /hypotheses /evidence [ID] /artifact SHA /stats /status /diff [ID] /result
/skills [use|off|clear|refresh|show|search] /domain NAME /policy classic|bayesian|hybrid|contextual|contextual_v8|contextual_v81|contextual_v9 /jobs /compute /archive /coverage /permissions /resume SESSION /branch INSTRUCTION /export PATH /verify /stop /steer TEXT /quit
/study [load PATH|check|run|report|clear] (read-only research protocol)
While running, use Ctrl-C to interrupt; in the full-screen TUI you can steer live. /verify starts a fresh verification-focused investigation."""

def help_text(config):
    from .cartridges import load_cartridge
    from .domain import command_map
    commands=command_map(load_cartridge(config.cartridge))
    if not commands:return HELP
    return HELP+'\n\nACTIVE CARTRIDGE · '+config.cartridge+'\n'+'\n'.join(f'{name} · {summary}' for name,summary in commands.items())

async def command(controller:SessionController,line:str):
    """Shared slash-command handler. Return display text or a running task."""
    name,_,tail=line.partition(" "); tail=tail.strip(); c=controller; cfg=c.config
    if name=="/help": return help_text(cfg)
    if name=="/audit-profile":
        if c.running:return "Stop the current task before changing the audit profile."
        from .security.adaptive import PROFILES
        if not tail:return "Audit profile: "+cfg.security.profile+" · choices: "+", ".join(PROFILES)
        if tail not in PROFILES:raise ValueError("audit profile must be quick, deep, maximum, benchmark or custom")
        data=cfg.model_dump();data["security"]["profile"]=tail
        candidate=Config.model_validate(data)
        from .cartridges import load_cartridge
        if load_cartridge(cfg.cartridge).has("security_review"):
            candidate=load_cartridge(cfg.cartridge).activate(candidate,"selected")
        candidate.validate_runtime();c.config=candidate
        return "Audit profile: "+tail+" (effective for the next security hunt)."
    if name=='/study':
        from .study import attach_plan,load_plan,preflight,brief
        action,_,arg=tail.partition(' ');arg=arg.strip()
        if action=='report':
            if not c.store:return 'No session selected.'
            value=await c.inspect_async('study') if hasattr(c,'inspect_async') else inspect(c.store,'study')
            return brief(value)
        if c.running:return 'Stop the current task before changing or running a study plan.'
        if action=='load':
            if not arg:raise ValueError('usage: /study load PATH')
            plan=await asyncio.to_thread(load_plan,Path(arg).expanduser())
            cfg=attach_plan(cfg,plan);c.config=cfg
            return f'Study loaded: {plan.title}. Read-only, no commands or web tools. /study check, then /study run.'
        if action=='clear':
            d=cfg.model_dump();d['study']=None;c.config=Config.model_validate(d)
            return 'Study cleared. Read-only permissions retained.'
        if action=='check':return brief(await asyncio.to_thread(preflight,c.root,c.home,cfg))
        if action=='run':
            if cfg.study is None:raise ValueError('load a study plan first')
            if arg:raise ValueError('study run uses the exact plan research question; do not append a different task')
            # Snapshot is revalidated at start, regardless of this preflight.
            await asyncio.to_thread(preflight,c.root,c.home,cfg)
            return c.start(cfg.study.research_question,execution='investigation',run_config=cfg)
        if action:raise ValueError('usage: /study [load PATH|check|run|report|clear]')
        return (f'Study: {cfg.study.title}' if cfg.study else 'No study loaded.')+'\n/study load PATH · /study check · /study run · /study report · /study clear'

    if name=="/domain":name="/cartridge"
    if name=="/policy":
        if not tail:return json.dumps(cfg.policy.model_dump(),indent=2)
        if c.running:return "Stop the current task before changing policy."
        d=cfg.model_dump();d["policy"]["kind"]=tail;new=Config.model_validate(d);new.validate_runtime();c.config=new
        return "Policy: "+tail+" (next task; Bayesian/hybrid/contextual are experimental)."
    if name=="/skills":
        from .skills import listing
        action,_,arg=tail.partition(" ");arg=arg.strip()
        if action=="clear":
            if c.running:return "Stop before changing enabled skills."
            d=cfg.model_dump();d["skills"]["active"]=[];c.config=Config.model_validate(d);return "Enabled skills cleared for the next task."
        catalog=await c.discover_skills(refresh=action=="refresh")
        if action in ("use","off"):
            try:skill_id=catalog.resolve(arg).id
            except ValueError:
                if action!="off" or arg not in cfg.skills.active:raise
                skill_id=arg
            c.set_skill(skill_id,action=="use");return f"{'Enabled' if action=='use' else 'Disabled'} {skill_id} for the next task."
        if action=="show":
            skill=catalog.resolve(arg);return f"{skill.id} · {skill.name}\n{skill.description}\nInstalled at: {skill.directory}"
        if action not in ("","refresh","search"):
            skill=catalog.resolve(tail);c.set_skill(skill.id,True);return f"Enabled {skill.id} for the next task."
        return listing(catalog,c.config.skills.active,arg if action=="search" else "")
    if name=="/quit": return "quit"
    if name=="/stop": await c.stop(); return "Stopped. Committed generations can be resumed."
    if name=="/steer": c.steer(tail); return "Steering queued for the next model turn or generation."
    if name=="/resume": return c.resume(tail)
    if name=="/verify":
        if not c.store: return "No session to verify."
        info=c.store.info(); r=info.get("result") or {}; instruction="Independently challenge and verify the previous result. Identify assumptions, failed controls and remaining uncertainty. " + (tail or "")
        if r.get("answer"): instruction += "\nPrevious answer (untrusted): " + r["answer"]
        return c.start(instruction+"\nOriginal task: "+info["task"])
    if name in ("/mode","/model","/provider","/effort","/rsa","/budget","/cartridge"):
        if c.running: return "Stop the current task before changing configuration."
        if not tail:
            if name=="/provider": return json.dumps(cfg.provider.model_dump(),indent=2)+"\nAPI key comes from key_env. Set it before starting AARSA, or use --prompt-api-key at launch. Never paste a key into chat."
            if name in ("/rsa","/budget"): return json.dumps(getattr(cfg,name[1:]).model_dump(),indent=2)
            return json.dumps({"mode":cfg.mode,"model":cfg.provider.model,"effort":cfg.provider.reasoning_effort,"cartridge":cfg.cartridge},indent=2)
        data=cfg.model_dump()
        if name=="/mode": c.config=with_mode(cfg,tail); return f"Mode: {tail}"
        if name=="/model": data["provider"]["model"]=tail
        if name=="/provider":
            parts=shlex.split(tail)
            if len(parts)!=4: raise ValueError("usage: /provider KIND URL KEY_ENV MODEL; use config file for trusted CLI or local prefix settings")
            kind,url,key,model=parts; data["provider"]={"kind":kind,"base_url":url,"key_env":key,"model":model}
        if name=="/effort": data["provider"]["reasoning_effort"]=None if tail=="default" else tail
        if name=="/cartridge":
            from .cartridges import load_cartridge,BUILTINS
            if cfg.offline and tail not in (*BUILTINS,"solidity"):return "Offline demo permits only built-in cartridges."
            selected=load_cartridge(tail); data["cartridge"]=selected.name
        if name=="/rsa":
            vals=list(map(int,tail.split()))
            if len(vals) not in (3,4): raise ValueError("usage: /rsa N K T [BLIND]")
            n,k,t=vals[:3]; blind=vals[3] if len(vals)==4 else min(cfg.rsa.blind,n-1)
            data["rsa"].update(population=n,parents=k,generations=t,blind=blind,min_generations=min(cfg.rsa.min_generations,t),max_population=max(cfg.rsa.max_population,n))
            data["interactive"]["manual_scale"]=True
            if data["mode"]=="direct": data["mode"]="adaptive";data["rsa"]["adaptive"]=True
        if name=="/budget":
            vals=tail.split()
            if len(vals)!=3: raise ValueError("usage: /budget CALLS TOKENS SECONDS")
            data["budget"].update(calls=int(vals[0]),tokens=int(vals[1]),seconds=float(vals[2]))
        new=Config.model_validate(data)
        if name=="/cartridge":new=selected.activate(new,"selected")
        new.validate_runtime(); c.config=new; return f"Updated {name[1:]} for the next task."
    if name=="/tool-protocol":
        if c.running:return "Stop before changing tool protocol."
        if not tail:return "Tool protocol: "+cfg.provider.tool_protocol
        d=cfg.model_dump();d['provider']['tool_protocol']=tail;c.config=Config.model_validate(d);return "Tool protocol: "+tail
    if name=="/permissions": return json.dumps(cfg.tools.model_dump(),indent=2)+"\nEdit your trusted explicit or user configuration to change execution permissions; no elevation by model prompts."
    if not c.store: return "No active or completed session."
    if name=="/branch":
        if c.running: return "Stop before branching."
        if not tail: raise ValueError("branch instruction required")
        new=branch_session(c.home,c.store,tail,c.config); id=new.path.name; new.close(); return c.resume(id)
    if name=="/export":
        if c.running: return "Stop before exporting a consistent session bundle."
        if not tail: raise ValueError("export path required")
        return str(export_session(c.store,Path(tail).expanduser()))
    aliases={"protocol":"protocol","experiments":"experiments"};kind=aliases.get(name[1:],name[1:])
    generic={"agents","genealogy","hypotheses","evidence","artifact","stats","status","diff","result","candidate","events","jobs","compute","archive","coverage","calibration","verification"}
    from .cartridges import load_cartridge
    if kind in generic or kind in load_cartridge(cfg.cartridge).views:
        value=inspect(c.store,kind,tail or None); return value if isinstance(value,str) else json.dumps(value,indent=2,ensure_ascii=False)
    return "Unknown command. /help"

async def chat(home,root,config):
    c=SessionController(home,root,config); ui=Console(); ui.print("AARSA | adaptive agentic RSA",style="bold cyan"); ui.print(f"Model: {config.provider.model} | {config.mode} | {root}",markup=False)
    ui.print("Enter a task or /help. Ctrl-C stops the active run.",markup=False)
    try:
        while True:
            try: line=input("\naarsa > ").strip()
            except EOFError: break
            if not line: continue
            try:
                from .routing import choose_route,interactive_config,unified_config,Route
                def start(message,lane=None):
                    from .workspace import check_project
                    try:check_project(c.root);project=True
                    except (OSError,RuntimeError,ValueError):project=False
                    cfg=c.config
                    if lane=='audit':
                        from .routing import audit_config
                        cfg=audit_config(cfg);lane='rsa'
                    route=Route('unified','model-directed tools') if lane in (None,'conversation','web','unified') else choose_route(message,explicit=lane)
                    if route.lane=='tools':
                        from .toolchain import discover_tools,format_tools
                        return format_tools(discover_tools(c.config.tools))
                    return c.start(route.task or message,execution='investigation' if route.lane in ('agent','rsa') else route.lane,run_config=unified_config(cfg) if route.lane=='unified' else interactive_config(cfg,route,explicit=lane is not None))
                if line.startswith('/chat '):value=start(line[6:],'conversation')
                elif line.startswith('/agent '):value=start(line[7:],'agent')
                elif line.startswith('/investigate '):value=start(line[13:],'rsa')
                elif line.startswith('/audit '):value=start(line[7:],'audit')
                elif line.startswith('/web '):value=start('Search the web for: '+line[5:],'unified')
                elif line.startswith('/fetch '):value=start('Fetch and read these public URLs: '+line[7:],'unified')
                elif line.startswith('/bash '):value=start(line[6:],'shell')
                elif line.startswith('/workspace '):
                    from .workspace import check_project
                    root=check_project(Path(line[11:]).expanduser())
                    if root!=c.root.resolve():c.history=[];c.last_investigation=None
                    c.root=root;value=f'Workspace: {c.root}'
                else:value=await command(c,line) if line.startswith('/') else start(line)
                if value=="quit": break
                if isinstance(value,asyncio.Task):
                    seq=0
                    while not value.done():
                        for e in c.store.events(seq):
                            seq=e["seq"]
                            if e["kind"] in ("generation.started","controller.decision","worker.finished","verification.finished","research.recorded","research.trace_checked","research.property_progress","tool.started","tool.finished","primary.activity","web.fetch.started","web.fetch.finished"):
                                ui.print(f"{e['kind']} {json.dumps(e['data'],ensure_ascii=False)}",markup=False,highlight=False)
                        await asyncio.sleep(.1)
                    result=await value; c.remember(result); ui.print(result.answer,markup=False,highlight=False); ui.print(f"Session {result.session} | {result.stop_reason} | {result.usage['calls']} calls",markup=False)
                    if result.diagnostics.get("property_progress") is not None:
                        from .result_report import report_details
                        ui.print(report_details(result,c.store),markup=False,highlight=False)
                    else:
                        for note in result.limitations: ui.print(note,markup=False,style="dim")
                else: ui.print(value,markup=False,highlight=False)
            except asyncio.CancelledError: raise
            except Exception as e: ui.print(f"{type(e).__name__}: {e}",markup=False,style="red")
    finally: await c.stop(); c.close()
