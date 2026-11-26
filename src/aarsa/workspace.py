from __future__ import annotations
import fnmatch
import os
import shutil
import stat
import tempfile
from pathlib import Path
from .config import ToolConfig
from .store import Store, digest, dumps
import json

class WorkspaceError(RuntimeError): pass

def ignored(rel: Path, patterns: list[str]) -> bool:
    # Slash-containing patterns are workspace-relative subtree paths, not
    # global basename globs. They protect the precise session-state directory.
    for pattern in [*ToolConfig().ignore,*patterns]:
        if "/" in pattern:
            if pattern.startswith("./"):pattern=pattern[2:]
            if any(fnmatch.fnmatch(Path(*rel.parts[:i]).as_posix(),pattern) for i in range(1,len(rel.parts)+1)):return True
        elif any(fnmatch.fnmatch(part,pattern) for part in rel.parts):return True
    return False

def check_project(root: Path):
    root=root.expanduser().resolve(); user=Path.home().resolve()
    if root==user or user.is_relative_to(root):
        raise WorkspaceError("Home/system directory is not an authorized project. Use /workspace PATH or /chat MESSAGE (no files).")
    if not root.is_dir():raise WorkspaceError("Workspace is not a directory. Use /workspace PATH.")
    return root

def discover_project(start:Path):
    """Find a nearby explicit project marker without walking home or its ancestors."""
    start=start.resolve();home=Path.home().resolve()
    for directory in (start,*start.parents):
        if directory==home or home.is_relative_to(directory):break
        if any((directory/marker).exists() for marker in ('.git','aarsa.toml','pyproject.toml','package.json','Cargo.toml','go.mod','foundry.toml','hardhat.config.js','hardhat.config.ts','CMakeLists.txt','Makefile')):return directory
    return None

def generated_roots(root: Path, cfg: ToolConfig):
    if cfg.generated_policy != "auto":return []
    candidates=[]
    if (root/'foundry.toml').is_file():candidates.extend(['out','cache','broadcast'])
    if any((root/name).is_file() for name in ('hardhat.config.js','hardhat.config.ts','hardhat.config.cjs','hardhat.config.mjs')):candidates.extend(['artifacts','cache'])
    # Do not hide source files stored in a nonstandard directory named out/cache.
    result=[]
    for name in dict.fromkeys(candidates):
        folder=root/name
        if folder.is_symlink():continue
        if folder.is_dir() and any(p.suffix.lower() in ('.sol','.vy','.yul','.move','.rs','.py','.js','.ts','.c','.cpp','.h') for p in folder.rglob('*') if p.is_file() and not p.is_symlink()):continue
        result.append(name)
    return result

def project_config(config,root,home):
    from .config import Config
    root=check_project(root); home=home.expanduser().resolve()
    if root==home or root.is_relative_to(home):raise WorkspaceError("Choose a workspace outside AARSA session storage.")
    import glob
    patterns=["./.aarsa-lab",*["./"+glob.escape(name) for name in generated_roots(root,config.tools)]]
    if (root/".aarsa-lab").exists():raise WorkspaceError("Reserved .aarsa-lab directory exists in original project; move it before snapshot.")
    if home.is_relative_to(root):
        patterns.append("./"+glob.escape(home.relative_to(root).as_posix()))
    if patterns:
        data=config.model_dump();data['tools']['ignore']=list(dict.fromkeys([*config.tools.ignore,*patterns]));return Config.model_validate(data)
    return config


def safe_path(root: Path, name: str, patterns: list[str]) -> Path:
    rel=Path(name)
    if rel.is_absolute() or ".." in rel.parts or ignored(rel,patterns) or "\x00" in name: raise WorkspaceError("unsafe or excluded path")
    path=root/rel; current=root
    for part in rel.parts:
        current=current/part
        if current.is_symlink(): raise WorkspaceError("symlinks are not permitted")
    if not path.resolve().is_relative_to(root.resolve()): raise WorkspaceError("path escapes workspace")
    return path

def scan(root: Path, cfg: ToolConfig) -> dict[str,bytes]:
    result={}; total=0
    for base,dirs,files in os.walk(root,followlinks=False):
        b=Path(base)
        dirs[:]=sorted(d for d in dirs if not ignored((b/d).relative_to(root),cfg.ignore) and not (b/d).is_symlink())
        for name in sorted(files):
            p=b/name; rel=p.relative_to(root)
            if ignored(rel,cfg.ignore) or p.is_symlink(): continue
            s=p.stat()
            if not stat.S_ISREG(s.st_mode): continue
            if s.st_size>cfg.max_file_bytes: raise WorkspaceError(f"file exceeds configured limit: {rel}")
            total+=s.st_size
            if total>cfg.max_workspace_bytes: raise WorkspaceError("workspace exceeds configured size limit")
            data=p.read_bytes()
            if len(data)>cfg.max_file_bytes or len(data)!=s.st_size: raise WorkspaceError(f"file changed during snapshot: {rel}")
            result[rel.as_posix()]=data
    return result

class Workspace:
    def __init__(self,store: Store,cfg: ToolConfig): self.store=store; self.cfg=cfg
    def snapshot(self,root: Path):
        root=check_project(root)
        if self.store.path.is_relative_to(root.resolve()):
            relative=self.store.path.relative_to(root.resolve())
            if not ignored(relative,self.cfg.ignore): raise WorkspaceError("session directory must be outside workspace or excluded")
        files=scan(root,self.cfg)
        manifest={p:{"sha":self.store.put(b),"mode":stat.S_IMODE((root/p).stat().st_mode)&0o777} for p,b in files.items()}
        self.store.set_meta("baseline",manifest)
        # Build-info is input data, not executable authority. It is intentionally
        # stored outside the replay manifest and bounded independently.
        from .build_inputs import capture_build_info
        capture_build_info(self.store,root,self.cfg)
        self.store.event("workspace.snapshot",files=len(manifest),bytes=sum(map(len,files.values())),generated=self.store.meta('generated_inputs',{}).get('excluded_roots',[]))
    def baseline(self):
        m=self.store.meta("baseline")
        if m is None: raise WorkspaceError("missing workspace snapshot")
        return m
    def checkout(self,path: Path):
        path.mkdir(parents=True,exist_ok=False)
        for name,entry in self.baseline().items():
            p=safe_path(path,name,self.cfg.ignore); p.parent.mkdir(parents=True,exist_ok=True); p.write_bytes(self.store.get(entry["sha"])); p.chmod(entry["mode"] & 0o777)
    def changes(self,root: Path) -> str | None:
        base=self.baseline(); now=scan(root,self.cfg); manifest=[]
        for name in sorted(set(base)|set(now)):
            before=base.get(name); after=digest(now[name]) if name in now else None
            mode=stat.S_IMODE((root/name).stat().st_mode)&0o777 if name in now else None
            if before and before["sha"]==after and before["mode"]==mode: continue
            if after: self.store.put(now[name])
            manifest.append(dict(path=name,before=before,after={"sha":after,"mode":mode} if after else None))
        return self.store.put(dumps(manifest).encode()) if manifest else None
    def manifest(self,hash_: str):
        entries=json.loads(self.store.get(hash_)); base=self.baseline(); seen=set()
        if not isinstance(entries,list): raise WorkspaceError("invalid change manifest")
        for e in entries:
            name=e["path"]
            if name in seen or e["before"]!=base.get(name): raise WorkspaceError("manifest baseline mismatch")
            seen.add(name)
            if e["after"] is not None:
                if not 0<=e["after"]["mode"]<=0o777: raise WorkspaceError("unsafe file mode")
                self.store.get(e["after"]["sha"])
        return entries
    def apply(self,root: Path,hash_: str):
        entries=self.manifest(hash_); prepared=[]
        # Preflight every path and byte before modifying any file. No concurrent writer guarantee.
        for e in entries:
            p=safe_path(root,e["path"],self.cfg.ignore); before=e["before"]
            if p.exists() and not p.is_file(): raise WorkspaceError(f"not a regular file: {e['path']}")
            if before is None and p.exists(): raise WorkspaceError(f"file already exists: {e['path']}")
            if before is not None and (not p.is_file() or digest(p.read_bytes())!=before["sha"] or stat.S_IMODE(p.stat().st_mode)!=before["mode"]): raise WorkspaceError(f"baseline conflict: {e['path']}")
            after=e["after"]; prepared.append((p,after,self.store.get(after["sha"]) if after else None))
        for p,after,data in prepared:
            if after is None: p.unlink()
            else: atomic_write(p,data,after["mode"])
    def state_hash(self, root: Path):
        """Canonical digest of captured bytes and modes, independent of checkout path."""
        files=scan(root,self.cfg)
        return digest(dumps({n:{"sha":digest(b),"mode":stat.S_IMODE((root/n).stat().st_mode)&0o777} for n,b in files.items()}).encode())
    def merge(self, root: Path, hash_: str):
        """Merge parent edits relative to immutable common base. Preflight conflicts
        before writing; merge disjoint text hunks, never silently resolve overlap."""
        prepared=[]
        for e in self.manifest(hash_):
            p=safe_path(root,e['path'],self.cfg.ignore); before=e['before']; after=e['after']
            if p.exists() and not p.is_file():raise WorkspaceError('not a regular file: '+e['path'])
            current=p.read_bytes() if p.is_file() else None
            base=self.store.get(before['sha']) if before else None
            incoming=self.store.get(after['sha']) if after else None
            current_mode=stat.S_IMODE(p.stat().st_mode)&0o777 if p.is_file() else None
            base_mode=before['mode'] if before else None; incoming_mode=after['mode'] if after else None
            if current==incoming and current_mode==incoming_mode:continue
            if current==base and current_mode==base_mode: merged=incoming; mode=incoming_mode
            elif incoming==base and incoming_mode==base_mode:continue
            elif None in (current,base,incoming):raise WorkspaceError('three-way add/delete conflict: '+e['path'])
            else:
                if current_mode!=base_mode and incoming_mode!=base_mode and current_mode!=incoming_mode:raise WorkspaceError('three-way mode conflict: '+e['path'])
                mode=incoming_mode if current_mode==base_mode else current_mode
                merged=merge_text(base,current,incoming,e['path'])
            prepared.append((p,merged,mode))
        for p,data,mode in prepared:
            if data is None:p.unlink()
            else:atomic_write(p,data,mode)
    def diff(self,h):
        import difflib
        out=[]
        for e in self.manifest(h):
            a=self.store.get(e["before"]["sha"]) if e["before"] else b""; b=self.store.get(e["after"]["sha"]) if e["after"] else b""
            name=e["path"]
            try: a1=a.decode().splitlines(keepends=True); b1=b.decode().splitlines(keepends=True)
            except UnicodeDecodeError: out.append(f"Binary file changed: {name}\n"); continue
            if e["before"] and e["after"] and e["before"]["mode"]!=e["after"]["mode"]: out.append(f"Mode changed: {name}\n")
            out.extend(difflib.unified_diff(a1,b1,fromfile="a/"+name,tofile="b/"+name))
        return "".join(out)

def atomic_write(path: Path,data: bytes,mode=0o644):
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f: f.write(data); f.flush(); os.fsync(f.fileno())
        os.chmod(tmp,mode&0o777); os.replace(tmp,path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)


def merge_text(base,left,right,name='file'):
    import difflib
    try: b,l,r=(x.decode('utf-8').splitlines(keepends=True) for x in (base,left,right))
    except UnicodeDecodeError:raise WorkspaceError('three-way binary conflict: '+name)
    def hunks(other):
        return [(i,j,other[k:m]) for tag,i,j,k,m in difflib.SequenceMatcher(None,b,other,autojunk=False).get_opcodes() if tag!='equal']
    edits=hunks(l)
    for i,j,lines in hunks(r):
        if (i,j,lines) in edits:continue
        for x,y,_ in edits:
            if (i==j==x==y) or max(i,x)<min(j,y) or (i==j and x<i<y) or (x==y and i<x<j):
                raise WorkspaceError('three-way overlapping changes: '+name)
        edits.append((i,j,lines))
    result=list(b)
    for i,j,lines in sorted(edits,key=lambda h:(h[0],h[1]),reverse=True):result[i:j]=lines
    return ''.join(result).encode()
