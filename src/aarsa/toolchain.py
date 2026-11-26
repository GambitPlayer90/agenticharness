"""Non-executing discovery of common development/auditing tools.

Search PATH and a bounded set of usual installation directories. Never walk
an entire home directory or run a discovered executable just to identify it.
"""
from __future__ import annotations
import os
import re
import shutil
from pathlib import Path

TOOLS = ('bash','git','rg','grep','find','sed','awk','python3','uv','pipx','node','npm','npx','yarn','pnpm','cargo','rustc','go','make','gcc','clang','forge','cast','anvil','chisel','solc','solc-select','hardhat','slither','crytic-compile','wake','aderyn','echidna','echidna-test','medusa','halmos','hevm','myth','mythril','semgrep','ityfuzz','z3','bwrap','docker','codex','opencode')


# Deliberate user opt-in; discovery itself grants no permissions.
LOCAL_COMMANDS=tuple(n for n in TOOLS if n not in ("docker","codex","opencode","bwrap"))

def runtime_path(cfg):
    paths=[str(p) for p in configured_dirs(cfg)]
    if cfg.execution == "trusted":
        home=Path.home()
        paths += [str(home / x) for x in (".foundry/bin",".local/bin",".cargo/bin","go/bin",".rye/shims")]
        paths += [x for x in os.environ.get("PATH",os.defpath).split(os.pathsep) if x and Path(x).is_absolute()]
    return os.pathsep.join(dict.fromkeys([*paths,"/usr/local/bin","/usr/bin","/bin"]))

def configured_dirs(cfg):
    """Resolve explicitly allowed tool directories; do not mount home/system roots."""
    out=[];home=Path.home().resolve()
    for item in cfg.tool_dirs:
        p=Path(item).expanduser().resolve()
        if not p.is_dir() or p==home or home.is_relative_to(p) or p in (Path('/tmp'),Path('/var'),Path('/etc'),Path('/proc'),Path('/dev'),Path('/run')):
            raise ValueError('tool_dirs must contain specific existing tool directories, not broad host roots')
        if any(x in p.parts for x in ('.ssh','.gnupg','.aws')):raise ValueError('credential directories are not tool directories')
        if p not in out:out.append(p)
    return out


def discover_tools(cfg,names=None):
    if names is None:names=list(TOOLS)
    if not isinstance(names,list) or len(names)>100 or any(not isinstance(n,str) or not re.fullmatch(r'[A-Za-z0-9_.+-]{1,80}',n) or n in ('.','..') for n in names):raise ValueError('names must be executable basenames')
    home=Path.home();dirs=[*configured_dirs(cfg),home/'.foundry/bin',home/'.local/bin',home/'.cargo/bin',home/'go/bin',home/'.rye/shims']
    path=os.pathsep.join([*(str(p) for p in configured_dirs(cfg)),os.environ.get('PATH',os.defpath),*(str(p) for p in dirs)])
    results=[]
    for name in dict.fromkeys(names):
        found=shutil.which(name,path=path)
        if not found:
            for prefix in (home/'.local/share/pipx/venvs',home/'.local/pipx/venvs'):
                path2=prefix/name/'bin'/name
                if path2.is_file() and os.access(path2,os.X_OK):found=str(path2);break
        resolved=str(Path(found).resolve()) if found else None
        executable=Path(resolved) if resolved else None
        mounts=[Path(x) for x in ('/usr','/bin','/sbin','/lib','/lib64')]+configured_dirs(cfg)
        system=bool(executable and any(executable.is_relative_to(x) for x in mounts))
        runnable=bool(found and name in cfg.allowed_commands and cfg.execution!='disabled' and (cfg.execution=='trusted' or system))
        results.append({'name':name,'path':str(Path(found).absolute()) if found else None,'resolved':resolved,'allowed':runnable,'note':'explicit execution permission required' if found and not runnable else ''})
    return results


def find_executable(cfg,name):
    rows=discover_tools(cfg,[name]);return rows[0]['path']


def format_tools(rows):
    found=[r for r in rows if r['path']];missing=[r['name'] for r in rows if not r['path']]
    lines=['Installed tools (discovery only; no commands executed):']
    lines.extend(f"  {r['name']:<18} {r['path']}  [{'permitted' if r['allowed'] else 'not permitted'}]" for r in found)
    if not found:lines.append('  No matching tools found in PATH or known install directories.')
    if missing:lines.append('Not found: '+', '.join(missing))
    lines.append('Use /permissions to authorize commands. For sandboxed tools installed outside system paths, explicitly configure tool_dirs; do not mount your whole home directory.')
    return '\n'.join(lines)
