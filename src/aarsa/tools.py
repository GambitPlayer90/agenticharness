from __future__ import annotations
import asyncio
import json
import os
import shutil
import stat
import time
from pathlib import Path
from typing import Any
from .budget import Budget
from .config import ToolConfig
from .schema import Action
from .store import Store, digest, dumps
from .workspace import Workspace, safe_path, scan, atomic_write, ignored
from .process import execute

class ToolRunner:
    def __init__(self, store:Store, workspace:Workspace, root:Path, worker:str, budget:Budget, evidence=(), changes=(), read_only=False,domain_tools=(),project_history=False):
        self.store=store; self.workspace=workspace; self.root=root; self.worker=worker; self.budget=budget
        from .cartridges import tool_enabled, shared_tools
        from .managed_runtime import ManagedRuntime
        self.runtime=ManagedRuntime(self)
        self.project_history=project_history; self.cfg=workspace.cfg; self.allowed=set(evidence); self.changes=set(changes); self.read_only=read_only; self.domain_tools={t.name:t for t in (*domain_tools,*shared_tools(self.cfg)) if tool_enabled(t,self.cfg)}
    def observe(self,kind,source,raw,**meta):
        if kind in ('source','search','listing','command','edit'):
            meta.setdefault('baseline_sha',digest(dumps(self.workspace.baseline()).encode()))
        if kind in ('search','listing'):
            meta.setdefault('state_sha',self.workspace.state_hash(self.root))
        e=self.store.observe(self.worker,kind,source,raw,**meta); self.allowed.add(e.id)
        return dict(id=e.id,artifact=e.artifact,kind=kind,source=source,meta=meta)
    def path(self,name): return safe_path(self.root,name,self.cfg.ignore)
    async def run(self,argv:list[str],cwd=".",grader:Path|None=None,readonly_paths=(),*,timeout=None,on_output=None,env_overrides=None):
        self.runtime.guard()
        if self.read_only: raise PermissionError("scout commands are disabled")
        if self.cfg.execution=="disabled": raise PermissionError("command execution disabled")
        if not isinstance(argv,list) or not argv or len(argv)>100 or any(not isinstance(x,str) or len(x)>16000 or "\x00" in x for x in argv): raise ValueError("invalid argv")
        if argv[0] not in self.cfg.allowed_commands or Path(argv[0]).name!=argv[0]: raise PermissionError("command not explicitly allowlisted")
        from .toolchain import find_executable,configured_dirs,runtime_path
        exe=find_executable(self.cfg,argv[0]); directory=self.path(cwd)
        if not exe or not directory.is_dir(): raise ValueError("command or working directory unavailable")
        # No inherited credentials. Only a small host PATH and locale are passed.
        dirs=configured_dirs(self.cfg)
        env={"PATH":runtime_path(self.cfg),"LANG":"C.UTF-8","LC_ALL":"C.UTF-8","HOME":str(self.root),"TMPDIR":"/tmp","PYTHONDONTWRITEBYTECODE":"1"}
        overrides = dict(env_overrides or {})
        # Internal managed Foundry campaign parameters only, never arbitrary
        # environment injection or provider/credential forwarding.
        if overrides:
            if argv[:2] != ['forge','test'] or any(k not in ('FOUNDRY_INVARIANT_RUNS','FOUNDRY_INVARIANT_DEPTH','FOUNDRY_INVARIANT_SHRINK_RUN_LIMIT') or not isinstance(v,str) or not v.isdecimal() or len(v)>10 for k,v in overrides.items()):
                raise ValueError('invalid managed environment overrides')
            env.update(overrides)
        if grader is not None:
            env["AARSA_GRADER"]="/oracle" if self.cfg.execution=="bubblewrap" else str(grader)
            env["AARSA_WORKSPACE"]="/workspace" if self.cfg.execution=="bubblewrap" else str(self.root)
            env["AARSA_ANSWER"]=env["AARSA_GRADER"]+"/__aarsa_answer.txt"
            env["AARSA_FINDINGS"]=env["AARSA_GRADER"]+"/__aarsa_findings.json"
            argv=[argv[0],*[a.replace("{grader}",env["AARSA_GRADER"]).replace("{workspace}",env["AARSA_WORKSPACE"]).replace("{answer}",env["AARSA_ANSWER"]).replace("{findings}",env["AARSA_FINDINGS"]) for a in argv[1:]]]
        if self.cfg.execution=="bubblewrap":
            bwrap=shutil.which("bwrap")
            if not bwrap: raise RuntimeError("bubblewrap not installed; no unsafe fallback")
            command=[bwrap,"--unshare-all","--die-with-parent","--new-session","--cap-drop","ALL","--proc","/proc","--dev","/dev","--tmpfs","/tmp","--tmpfs","/home","--tmpfs","/run"]
            for mount in ("/usr","/bin","/sbin","/lib","/lib64"):
                if Path(mount).exists(): command += ["--ro-bind",mount,mount]
            exe=str(Path(exe).resolve())
            if not any(Path(exe).is_relative_to(Path(m)) for m in ("/usr","/bin","/sbin","/lib","/lib64",*dirs)):
                raise PermissionError("sandboxed executable must be in a mounted system or explicitly configured tool directory")
            for path in dirs:
                if path.is_relative_to(self.store.path) or self.store.path.is_relative_to(path) or path.is_relative_to(self.root) or self.root.is_relative_to(path):
                    raise PermissionError("tool directory overlaps workspace/session storage")
                if not any(path.is_relative_to(Path(m)) for m in ("/usr","/bin","/sbin","/lib","/lib64")):
                    command += ["--ro-bind",str(path),str(path)]
            if grader is not None: command += ["--ro-bind",str(grader),"/oracle"]
            command += ["--bind",str(self.root),"/workspace"]
            for name in readonly_paths:
                path=self.path(name);command += ["--ro-bind",str(path),"/workspace/"+path.relative_to(self.root).as_posix()]
            command += ["--chdir","/workspace" if cwd=="." else "/workspace/"+directory.relative_to(self.root).as_posix(),"--setenv","HOME","/tmp","--",exe,*argv[1:]]
        else: command=[exe,*argv[1:]]
        if self.budget.remaining()<=0: raise TimeoutError("session time budget exhausted")
        # Bind a command observation to the precise pre-execution project state.
        before_state=self.workspace.state_hash(self.root)
        limit=min(self.cfg.timeout,self.budget.remaining(),self.cfg.timeout if timeout is None else timeout)
        if limit<=0:raise TimeoutError("command has no remaining time allowance")
        started=time.monotonic()
        result=await execute(command,directory,env,limit,self.cfg.max_output_bytes,on_output=on_output)
        elapsed=time.monotonic()-started
        after_state=self.workspace.state_hash(self.root)
        out_sha=self.store.put(result.stdout); err_sha=self.store.put(result.stderr)
        record={"elapsed_seconds":elapsed,"timeout_seconds":limit,"stdout_artifact":out_sha,"stderr_artifact":err_sha,"env_overrides":overrides,"argv":argv,"cwd":cwd,"exit_code":result.code,"timed_out":result.timed_out,"truncated":result.truncated,"stdout":result.stdout.decode(errors="replace"),"stderr":result.stderr.decode(errors="replace")}
        return self.observe("command",dumps(argv),dumps(record).encode(),env_overrides=overrides,elapsed_seconds=elapsed,timeout_seconds=limit,exit_code=result.code,timed_out=result.timed_out,truncated=result.truncated,stdout_artifact=out_sha,stderr_artifact=err_sha,state_before=before_state,state_after=after_state)
    @staticmethod
    def describe(a):
        k=a.args
        if a.name=='run':return ' '.join(str(x) for x in k.get('argv',[]))[:220]
        if a.name=='bash':return str(k.get('command',''))[:220]
        if a.name=='web_fetch':return str(k.get('url',''))[:220]
        if a.name=='research_record':return str(k.get('title',''))[:220]
        if a.name=='property_check':return str(k.get('property',''))[:220]
        return str(k.get('path',k.get('query',k.get('id',k.get('skill','')))))[:220]
    async def action(self,a:Action):
        detail=self.describe(a)
        self.store.event('tool.started',worker=self.worker,tool=a.name,detail=detail)
        result=await self._action(a)
        meta=result.get('meta',{})
        preview=''
        if a.name in ('run','bash') and 'artifact' in result:
            try:
                data=json.loads(self.store.get(result['artifact']));preview=(data.get('stdout','')+'\n'+data.get('stderr','')).strip()[:1200]
            except (ValueError,KeyError):pass
        elif a.name=='web_fetch' and 'artifact' in result:
            preview=f"{result.get('source','')} · {meta.get('characters',0)} extracted characters"
        elif a.name in ('discover_tools','web_search','web_find') and 'artifact' in result:
            try:preview=self.store.get(result['artifact']).decode(errors='replace')[:1200]
            except (ValueError,KeyError):pass
        self.store.event('tool.finished',worker=self.worker,tool=a.name,detail=detail,evidence=result.get('id'),error=result.get('error'),exit_code=meta.get('exit_code'),timed_out=meta.get('timed_out'),preview=preview)
        return result
    async def _action(self,a:Action):
        try:
            kw=a.args; n=a.name
            if n in ("write","delete","import_changes","run","bash","mcp","predicate_relation") or n=="experiment" and kw.get("op","run") not in ("list","inspect","diagnose","catalog"):self.runtime.guard()
            from .approvals import authorize
            await authorize(self,n,kw)
            if n=="discover_tools":
                from .toolchain import discover_tools
                rows=await asyncio.to_thread(discover_tools,self.cfg,kw.get('names'))
                return self.observe('tool_discovery','local executables',dumps(rows).encode())
            if n=="web_fetch":
                from .web_fetch import fetch
                if self.store.info()['config'].get('offline'):raise PermissionError('Offline session cannot retrieve public documents')
                if type(kw.get('refresh',False)) is not bool:raise ValueError('Invalid refresh flag')
                rec=await fetch(self.store,self.cfg,self.budget,kw['url'],refresh=kw.get('refresh',False))
                return self.observe('web_document',rec['url'],self.store.get(rec['text_artifact']),**rec)
            if n=="web_find":
                if kw['id'] not in self.allowed:raise PermissionError('Evidence outside this trajectory')
                e=self.store.evidence(kw['id']);q=kw['query']
                if e.kind!='web_document' or not isinstance(q,str) or not q or len(q)>1000:raise ValueError('Expected document evidence and a nonempty query')
                limit=min(50,max(1,int(kw.get('limit',15))))
                lines=self.store.get(e.artifact).decode(errors='replace').splitlines()
                matches=[{'line':i+1,'text':line[:2000]} for i,line in enumerate(lines) if q.casefold() in line.casefold()][:limit]
                return self.observe('web_find',e.source,dumps(matches).encode(),document=e.id,query=q)
            if n=="web_search":
                from .web_search import search
                record=await search(self.store,self.cfg,self.budget,kw['query'],kw.get('count'))
                return self.observe('web_search',record['query'],dumps(record).encode(),provider=record['provider'],retrieved_at=record['retrieved_at'])
            if n=="bash":
                if not isinstance(kw.get('command'),str) or len(kw['command'])>16000:raise ValueError('invalid shell command')
                return await self.run(['bash','--noprofile','--norc','-c',kw['command']],kw.get('cwd','.'))
            if n in ("skill_list","skill_read"):
                skills=self.store.meta("skills",[])
                if n=="skill_list":
                    return self.observe("skill_catalog","enabled skills",dumps([{"id":s["id"],"files":sorted(s["files"])} for s in skills if not kw.get("skill") or s["id"]==kw["skill"]]).encode())
                s=next((s for s in skills if s["id"]==kw["skill"]),None)
                if s is None or kw["path"] not in s["files"]:raise PermissionError("skill resource not in active immutable snapshot")
                raw=self.store.get(s["files"][kw["path"]]); offset=max(0,int(kw.get("offset",0))); length=min(100000,max(1,int(kw.get("length",10000))))
                record=self.observe("skill_resource",f"{s['id']}/{kw['path']}",raw,skill=s["id"],path=kw["path"])
                return {**record,"preview":raw[offset:offset+length].decode(errors="replace"),"offset":offset,"total_bytes":len(raw)}
            if n=="list":
                path=self.path(kw.get("path","."))
                if not path.is_dir(): raise ValueError("not a directory")
                entries=[]
                for base,dirs,files in os.walk(path,followlinks=False):
                    b=Path(base); dirs[:]=sorted(d for d in dirs if not ignored((b/d).relative_to(self.root),self.cfg.ignore) and not (b/d).is_symlink())
                    entries.extend((b/f).relative_to(self.root).as_posix() for f in sorted(files) if not ignored((b/f).relative_to(self.root),self.cfg.ignore) and not (b/f).is_symlink())
                return self.observe("listing",str(path.relative_to(self.root)),"\n".join(entries).encode())
            if n=="read":
                p=self.path(kw["path"]); st=p.stat()
                if not stat.S_ISREG(st.st_mode) or st.st_size>self.cfg.max_file_bytes: raise ValueError("not a regular file within size limit")
                data=p.read_bytes()
                if len(data)>self.cfg.max_file_bytes: raise ValueError("file too large")
                lines=data.decode("utf-8").splitlines(keepends=True); start=int(kw.get("start",1)); end=int(kw.get("end",max(start,min(len(lines),start+199))))
                if start<1 or end<start or end-start>2000: raise ValueError("invalid line range")
                if start>len(lines):raise ValueError(f"line range starts beyond end of file ({len(lines)} lines)")
                end=min(end,len(lines)); full_hash=self.store.put(data); selected="".join(lines[start-1:end]); source=p.relative_to(self.root).as_posix()
                # The raw artifact preserves exact UTF-8 source, not a paraphrase.
                return self.observe("source",f"{source}:{start}-{end}",selected.encode(),path=source,start=start,end=end,file_sha=full_hash)
            if n=="search":
                q=kw["query"]; case=bool(kw.get("case_sensitive",True)); path=self.path(kw.get("path","."))
                if not isinstance(q,str) or not q or len(q)>2000: raise ValueError("invalid search query")
                needle=q if case else q.casefold()
                records=[]; files={}; max_matches=min(1000,max(1,int(kw.get("limit",100))))
                for name,raw in scan(self.root,self.cfg).items():
                    if not (self.root/name).is_relative_to(path): continue
                    try: lines=raw.decode("utf-8").splitlines()
                    except UnicodeDecodeError: continue
                    for i,line in enumerate(lines,1):
                        if needle in (line if case else line.casefold()):
                            if name not in files: files[name]=self.store.put(raw)
                            records.append(f"{name}:{i}: {line}")
                        if len(records)>=max_matches: break
                    if len(records)>=max_matches: break
                return self.observe("search",q,"\n".join(records).encode(),limit=max_matches,possibly_truncated=len(records)>=max_matches,files=files)
            if n=="artifact":
                id=kw["id"]
                if id not in self.allowed:
                    if not self.project_history:raise PermissionError("evidence outside this trajectory's authorized context")
                    from .project_memory import retrieve
                    e=retrieve(self,id)
                else:e=self.store.evidence(id)
                raw=self.store.get(e.artifact); start=max(0,int(kw.get("offset",0))); count=min(100000,max(1,int(kw.get("length",10000))))
                return dict(id=e.id,artifact=e.artifact,kind=e.kind,source=e.source,meta=e.meta,preview=raw[start:start+count].decode(errors="replace"),offset=start,total_bytes=len(raw))
            if n in ("write","delete","import_changes"):
                if self.read_only or not self.cfg.allow_edits: raise PermissionError("workspace editing disabled")
                if n=="import_changes":
                    h=kw["hash"]
                    if h not in self.changes: raise PermissionError("change manifest not from a parent")
                    self.workspace.merge(self.root,h); return self.observe("edit","import_changes",h.encode())
                p=self.path(kw["path"])
                if n=="write":
                    data=kw["content"].encode(); mode=p.stat().st_mode&0o777 if p.exists() else 0o644
                    if len(data)>self.cfg.max_file_bytes: raise ValueError("file too large")
                    atomic_write(p,data,mode); return self.observe("edit",kw["path"],data,operation="write")
                p.unlink(); return self.observe("edit",kw["path"],b"",operation="delete")
            if n=="run": return await self.run(kw["argv"],kw.get("cwd","."))
            if n in self.domain_tools:
                spec=self.domain_tools[n]
                if self.read_only and not spec.read_only: raise PermissionError("domain tool not read-only")
                value=await spec.handler(self,kw)
                if n in ('research_record','property_check'):
                    return value
                if n=='research_query':
                    return self.observe('research_index',n,dumps(value).encode(),baseline_sha=value['baseline'],op=value['op'],next_offset=value.get('next_offset'),total=value.get('total'))
                return self.observe("domain_tool",n,dumps(value).encode())
            raise ValueError("unsupported or disabled tool here")
        except asyncio.CancelledError: raise
        except Exception as e:
            # Errors are observations of failure, never evidence of success.
            return dict(error=f"{type(e).__name__}: {str(e)[:500]}",tool=a.name)
    def preview(self, record:dict[str,Any], chars:int):
        if "artifact" not in record or "preview" in record: return record
        raw=self.store.get(record["artifact"]); text=raw.decode(errors="replace")
        return {**record,"preview":text[:chars],"truncated_preview":len(text)>chars,"total_bytes":len(raw)}
