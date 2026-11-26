"""Frontend-independent session API and inspection helpers."""
from __future__ import annotations
import asyncio
import json
from pathlib import Path
from .config import Config
from .engine import Engine, new_session, open_session
from .schema import Result
from .store import Store
from .workspace import Workspace

class SessionController:
    def __init__(self,home:Path,root:Path,config:Config):
        self.home=home; self.root=root; self.config=config; self.store:Store|None=None; self.engine:Engine|None=None; self.task:asyncio.Task|None=None; self.history=[]; self.last_investigation=None; self.skill_catalog=None; self._skill_roots=None
    async def discover_skills(self,refresh=False):
        from .skills import discover
        roots=tuple(self.config.skills.roots)
        if refresh or self.skill_catalog is None or self._skill_roots!=roots:
            catalog=await asyncio.to_thread(discover,roots)
            if tuple(self.config.skills.roots)==roots:
                self.skill_catalog=catalog;self._skill_roots=roots
            return catalog
        return self.skill_catalog
    def set_skill(self,id,enabled):
        if self.running: raise RuntimeError("Stop before changing enabled skills")
        data=self.config.model_dump();active=data["skills"]["active"]
        if self.skill_catalog is not None:
            resolved=[]
            for value in active:
                try:value=self.skill_catalog.resolve(value).id
                except ValueError:pass
                if value not in resolved:resolved.append(value)
            active[:]=resolved
        if enabled and id not in active:active.append(id)
        elif not enabled:data["skills"]["active"]=[x for x in active if x!=id]
        self.config=Config.model_validate(data)
    @property
    def running(self): return self.task is not None and not self.task.done()
    def start(self,text,*,execution="investigation",run_config=None):
        if self.running: raise RuntimeError("a task is already running; steer or stop it first")
        if self.store: self.store.close()
        self.store=new_session(self.home,text,run_config or self.config,self.root,self.history,execution=execution,last_investigation=self.last_investigation); self.engine=Engine(self.store); self.task=asyncio.create_task(self.engine.run()); return self.task
    def resume(self,id):
        if self.running: raise RuntimeError("stop active task first")
        if self.store: self.store.close()
        self.store=open_session(self.home,id); info=self.store.info()
        if self.config.offline and not info['config'].get('offline'):
            self.store.close();self.store=None;raise ValueError('Offline demo cannot resume a non-offline session.')
        self.root=Path(info["root"]); self.config=Config.model_validate(info["config"]); self.history=self.store.meta("history",[]);self.last_investigation=self.store.meta("last_investigation"); self.engine=Engine(self.store); self.task=asyncio.create_task(self.engine.run()); return self.task
    def steer(self,text):
        if not self.running or not self.engine: raise RuntimeError("no active investigation")
        self.engine.steer(text)
    async def stop(self):
        if self.running:
            self.task.cancel()
            try: await self.task
            except asyncio.CancelledError: pass
    def remember(self,result:Result):
        self.history.extend([{"role":"user","content":result.task},{"role":"assistant","content":result.answer,"session":result.session}])
        if self.store and self.store.meta('execution','investigation')=='investigation':
            self.last_investigation={'session':result.session,'task':result.task,'answer':result.answer[:24000],'stop_reason':result.stop_reason,'selected':result.selected,'discoveries':result.discoveries[:12]}

    def close(self):
        if self.running: raise RuntimeError("stop active task before closing")
        if self.store: self.store.close(); self.store=None

def inspect(store:Store,kind:str,identifier:str|None=None):
    info=store.info()
    from .cartridges import load_cartridge
    cartridge=load_cartridge(Config.model_validate(info['config']).cartridge)
    if kind in cartridge.views:
        return cartridge.inspect(store,kind,identifier)
    if kind=="study":
        from .study import report
        return report(store)
    if kind=="status": return {k:info[k] for k in ("id","task","root","status","checkpoint")}|{"usage":store.usage()}
    if kind=="events": return store.events(limit=100000)
    if kind=="skills": return store.meta("skills",[])
    if kind=="approvals":
        from .approvals import list_requests
        return list_requests(store,pending_only=identifier=="pending")
    if kind=="calibration":
        from .calibration import calibration_report
        return calibration_report(store)
    if kind=="compute":
        from .local_usage import summarize
        value={"policy":info["config"].get("policy",{"kind":"classic"}),"usage":store.usage(),"outcomes":store.meta("v6/outcomes",[]),"attempts":store.meta("v6/attempts",{}),"policy_state_schema":(store.meta("policy/state/v1") or {}).get("schema_version"),"local_command_usage":summarize(store),"note":"Outcome labels are separate from audit evidence. Unlabelled outcomes are not successes."}
        if value["policy"]["kind"] in ("contextual","contextual_v8","contextual_v81","contextual_v9"):
            value.update(progress=store.meta("v7/progress",[]),gates=store.meta("v7/gates",{}),pending=store.meta("v7/pending",{}))
            value["recent_dispatches"]=[json.loads(r[0]) for r in reversed(store.db.execute("SELECT data FROM events WHERE kind='policy.dispatch' ORDER BY seq DESC LIMIT 20").fetchall())]
        return value
    if kind=="review_v8":
        from .review_v8 import build_review
        from .schema import Review
        candidates=store.candidates()
        reviews={c.id: Review.model_validate(r) for c in candidates if (r:=store.meta("review/"+c.id))}
        return build_review(store,candidates,reviews)
    if kind=="archive": return store.meta("v6/archive",{})
    if kind=="jobs":
        rows=[]
        for key,value in store.db.execute("SELECT key,value FROM metadata WHERE key LIKE ? ORDER BY key",("v6/campaigns/%",)):
            for item in json.loads(value):
                row={"worker":key.removeprefix("v6/campaigns/"),**item}
                if row["status"]=="running" and info["status"] not in ("running", "ready"):row["status"]="interrupted_unconfirmed"
                rows.append(row)
        for key,value in store.db.execute("SELECT key,value FROM metadata WHERE key LIKE ? ORDER BY key",("v61/jobs/%",)):
            for item in json.loads(value):
                row={"worker":key.removeprefix("v61/jobs/"),**item}
                if row["status"]=="running" and info["status"] not in ("running","ready"):row["status"]="interrupted_unconfirmed"
                rows.append(row)
        return sorted(rows,key=lambda r:r.get("started",0),reverse=True)
    if kind=="coverage":
        if store.meta("baseline") is None:return {"status":"No project snapshot."}
        from .coverage import coverage
        return {"scope":store.meta("audit_scope",{}),"result":coverage(store,store.meta("baseline"),{e.id for e in store.all_evidence()}),"note":"Source reads are not semantic or execution coverage."}
    if kind=="properties":
        from .property_lab import summarize
        manifest=store.meta("baseline")
        if manifest is None:return {"status":"No project research in this session."}
        summary=summarize(store,{e.id for e in store.all_evidence()},manifest)
        return summary["rows"] if summary["rows"] else {"status":"No structured research records yet.","note":summary["note"]}
    if kind=="research":
        from .research import INDEX_VERSION
        from .store import digest,dumps
        manifest=store.meta("baseline")
        if manifest is None:return {"status":"No workspace snapshot for this session."}
        baseline=digest(dumps(manifest).encode());artifact=store.meta(f"research_index/{INDEX_VERSION}/{baseline}")
        if not artifact:return {"status":"No cached research index. Use the security cartridge and research_query to build it.","baseline":baseline}
        index=json.loads(store.get(artifact));return {"baseline":baseline,"artifact":artifact,"files":len(index["files"]),"symbols":len(index["symbols"]),"references":len(index["references"]),"warnings":index["warnings"],"limitations":index["limitations"]}
    if kind=="evidence":
        if identifier:
            e=store.evidence(identifier); return {**e.model_dump(),"content":store.get(e.artifact).decode(errors="replace")}
        return [e.model_dump() for e in store.all_evidence()]
    if kind=="artifact":
        if not identifier: raise ValueError("artifact hash required")
        return store.get(identifier).decode(errors="replace")
    if kind in ("agents","genealogy"):
        # Include in-flight workers too, without falsely implying completion.
        active={}
        for e in store.events(limit=100000):
            if e["kind"]=="worker.started": active[e["data"]["worker"]]={**e["data"],"status":"running"}
            if e["kind"] in ("worker.finished","worker.cancelled"):
                d=e["data"]; active.setdefault(d["worker"],{}).update(d|{"status":d.get("status","cancelled")})
        if info["status"]!="running":
            for row in active.values():
                if row["status"]=="running": row["status"]="uncommitted/interrupted"
        return list(active.values())
    if kind=="verification": return (info.get("result") or {}).get("reviews",info["checkpoint"].get("reviews",[]))
    if kind=="worker_detail":
        if not identifier:raise ValueError("worker ID required")
        records=[]
        try:
            c=store.candidate(identifier);records.append("Answer:\n"+c.answer);records.append("Hypotheses:\n"+"\n".join(h.status+": "+h.claim for h in c.hypotheses))
        except KeyError:pass
        for e in store.events(limit=100000):
            d=e["data"]
            if d.get("worker")==identifier:
                if e["kind"]=="trajectory.artifact":
                    records.append(f"{d.get('kind')} artifact {d.get('artifact')}")
                    if d.get('kind')=='response':
                        raw=store.get(d['artifact']).decode(errors='replace');records.append(raw[:6000]+('\n… use /artifact SHA for the complete response.' if len(raw)>6000 else ''))
                elif e["kind"] in ("worker.started","worker.progress","worker.finished","evidence.added","model.started","model.completed"):records.append(e["kind"]+" · "+" · ".join(f"{k}: {v}" for k,v in d.items() if k!="worker"))
        return "\n".join(records) or "No records for that worker."
    if kind=="hypotheses": return [{"candidate":c.id,"hypotheses":[h.model_dump() for h in c.hypotheses],"open_questions":c.open_questions,"rejected":c.rejected} for c in store.candidates()]
    if kind=="stats": return store.usage()|{"elapsed_seconds":store.meta("elapsed",0),"generation":info["checkpoint"]["generation"]}
    if kind=="candidate":
        if not identifier: raise ValueError("candidate ID required")
        return store.candidate(identifier).model_dump()
    if kind=="diff":
        id=identifier or (info.get("result") or {}).get("selected")
        if not id: raise ValueError("candidate ID required")
        c=store.candidate(id); return Workspace(store,Config.model_validate(info["config"]).tools).diff(c.changes) if c.changes else "No workspace changes."
    if kind=="result": return info["result"]
    raise ValueError(f"unknown inspection {kind}")

def branch_session(home:Path,source:Store,instruction:str,config:Config|None=None):
    """Fork a completed generation into a new session with immutable baseline and lineage.
    Inherited context is explicit user-provided conversational context, not hidden in blind rollouts.
    """
    from .engine import new_session
    import uuid,shutil
    info=source.info(); cfg=config or Config.model_validate(info["config"]); cfg.validate_runtime()
    if source.meta("study/pinned") is not None or cfg.study is not None:
        raise ValueError("Start a fresh study run rather than branching a pinned study.")
    if source.meta("execution") in ("conversation","unified","web") and source.meta("baseline") is None:
        history=list(source.meta("history",[])); history.extend([{"role":"user","content":info["task"]},{"role":"assistant","content":(info.get("result") or {}).get("answer","")}]); return new_session(home,instruction,cfg,Path(info["root"]),history,execution="unified")
    from .workspace import project_config
    cfg=project_config(cfg,Path(info["root"]),home);dest=Store(home/uuid.uuid4().hex)
    try:
        state=info["checkpoint"]; previous=[source.candidate(id) for id in state["population"]]
        # Copy existing artifacts by hash; verify on use. No original checkout drift.
        for file in source.artifacts.iterdir():
            if file.is_file() and len(file.name)==64: dest.put(source.get(file.name))
        dest.initialize(info["task"]+"\n\nUser branch instruction: "+instruction,cfg.model_dump(),Path(info["root"]))
        dest.set_meta("baseline",source.meta("baseline")); dest.set_meta("history",source.meta("history",[]))
        dest.set_meta('generated_inputs',source.meta('generated_inputs',{}))
        dest.set_meta('project_memory',source.meta('project_memory',{}))
        from .coverage import pin_scope
        pin_scope(dest,cfg,dest.meta('baseline'))
        if cfg.study is not None:
            from .study import pin
            pin(dest,cfg)
        if cfg.verify==Config.model_validate(info["config"]).verify and source.meta("oracle_manifest") is not None:dest.set_meta("oracle_manifest",source.meta("oracle_manifest"))
        else:
            from .oracles import pin_oracle
            pin_oracle(dest,cfg,Path(info["root"]).resolve())
        if cfg.skills==Config.model_validate(info["config"]).skills:
            dest.set_meta("skills",source.meta("skills",[]))
        else:
            from .skills import pin
            pin(dest,cfg.skills)
        dest.set_meta("branch_origin",{"session":info["id"],"generation":state["generation"]})
        for e in source.all_evidence(): dest.db.execute("INSERT INTO evidence VALUES(?,?)",(e.id,e.model_dump_json()))
        # Start a new population with selected parent states from the source checkpoint.
        # Renumber inherited candidates to generation zero; their IDs remain stable.
        inherited=[c.model_copy(update={"generation":0}) for c in previous]
        start={"generation":0,"population":[c.id for c in inherited],"archive":[],"reviews":[r for r in (info.get("result") or {}).get("reviews",state.get("reviews",[])) if r["candidate"] in {c.id for c in inherited} and cfg.verify==Config.model_validate(info["config"]).verify],"width":cfg.rsa.population,"stale":0,"signals":[],"branched":True}
        dest.checkpoint(start,inherited); dest.event("session.branched",source=info["id"],generation=state["generation"]); return dest
    except BaseException: dest.close(); raise

def export_session(store:Store,path:Path):
    """Portable full export (contains prompts, model responses and workspace snapshots)."""
    import zipfile
    path=path.resolve(); path.parent.mkdir(parents=True,exist_ok=True)
    # Online SQLite backup is consistent even when UI is reading.
    import sqlite3,tempfile
    with tempfile.TemporaryDirectory() as tmp:
        dbpath=Path(tmp)/"session.sqlite"; target=sqlite3.connect(dbpath)
        try:
            store.db.backup(target)
            # Keep a portable export self-contained, even without the shared journal.
            target.execute('INSERT OR REPLACE INTO metadata VALUES (?,?)',('history',json.dumps(store.meta('history',[]),ensure_ascii=False)))
            target.commit()
        finally: target.close()
        from .export_integrity import write
        return write(path,dbpath,store.artifacts)
