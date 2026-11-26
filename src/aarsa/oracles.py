"""User-owned oracle inputs, separately pinned at session initialization.

Protecting a script's bytes is not a proof that its dependencies are trustworthy.
A separately mounted oracle with a black-box assertion is the recommended design.
"""
from __future__ import annotations
import fnmatch
from pathlib import Path
from .store import digest
from .workspace import scan, safe_path, atomic_write, WorkspaceError

def matches(name,pattern):
    return fnmatch.fnmatchcase(name,pattern) or name.startswith(pattern+"/")

def pin_oracle(store, cfg, root):
    baseline=store.meta('baseline',{})
    paths=set(); patterns=set()
    for pattern in cfg.verify.protected_paths:
        pattern=pattern.removeprefix('./').rstrip('/')
        if not pattern or Path(pattern).is_absolute() or '..' in Path(pattern).parts:raise WorkspaceError('invalid protected oracle path')
        matched={n for n in baseline if matches(n,pattern)}
        if not matched:raise WorkspaceError('protected oracle path matches no captured files: '+pattern)
        paths.update(matched); patterns.add(pattern)
    # Protect literal workspace file/directory arguments. -c source and ordinary
    # options are user-owned strings, not files. Dynamic dependencies need globs.
    for argv in cfg.verify.checks:
        for arg in argv[1:]:
            rel=arg.removeprefix('./').rstrip('/')
            if rel and not rel.startswith('-') and not Path(rel).is_absolute():
                matched={n for n in baseline if n==rel or n.startswith(rel+'/')}
                if matched:paths.update(matched);patterns.add(rel)
    external={}
    if cfg.verify.oracle_directory:
        directory=Path(cfg.verify.oracle_directory).expanduser().resolve()
        if not directory.is_dir() or directory.is_relative_to(root) or root.is_relative_to(directory) or directory.is_relative_to(store.path) or store.path.is_relative_to(directory) or Path.home().resolve().is_relative_to(directory):
            raise WorkspaceError('oracle_directory must be separate from workspace and session storage')
        for name,raw in scan(directory,cfg.tools).items():
            external[name]={'sha':store.put(raw),'mode':(directory/name).stat().st_mode&0o777}
        if not external:raise WorkspaceError('empty oracle_directory')
    store.set_meta('oracle_manifest',{'protected':{n:baseline[n] for n in sorted(paths)},'external':external,'patterns':sorted(patterns)})

def manifest(store,cfg):
    # Legacy sessions: infer protections from their immutable baseline, not the
    # live workspace; never silently pin a new external oracle on resume.
    saved=store.meta('oracle_manifest')
    if saved is not None:return saved
    if cfg.verify.oracle_directory:raise WorkspaceError('external oracle not pinned; create a new session')
    pin_oracle(store,cfg,Path(store.info()['root']).resolve()); return store.meta('oracle_manifest')

def validate_inputs(root,protected,tools,patterns=(),exact=False):
    if exact or patterns:
        current=set(scan(root,tools))
        extra={n for n in current-set(protected) if exact or any(matches(n,p) for p in patterns)}
        if extra:raise WorkspaceError("candidate added protected oracle input: "+sorted(extra)[0])
    for n,entry in protected.items():
        path=safe_path(root,n,tools.ignore)
        if not path.is_file() or digest(path.read_bytes())!=entry['sha'] or path.stat().st_mode&0o777!=entry['mode']:
            raise WorkspaceError('candidate changed protected oracle input: '+n)

def materialize(store,manifest,root,tools):
    root.mkdir()
    for n,entry in manifest.items():
        p=safe_path(root,n,tools.ignore);atomic_write(p,store.get(entry['sha']),entry['mode'])
    return root
