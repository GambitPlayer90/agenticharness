"""Physical source observation accounting, not a semantic audit certificate."""
from __future__ import annotations
import re
from pathlib import PurePosixPath

SOURCE_SUFFIXES=('.sol','.vy','.yul')

def pin_scope(store,cfg,manifest):
    if cfg.cartridge not in ('security','solidity'):return
    paths=sorted(n for n in manifest if n.endswith(SOURCE_SUFFIXES))
    selectors=[PurePosixPath(x).as_posix() for x in cfg.security.review_scope]
    selected=set(paths) if not selectors else set()
    for selector in selectors:
        matches=[n for n in paths if selector=='.' or n==selector or n.startswith(selector.rstrip('/')+'/')]
        if not matches:raise ValueError('Audit scope has no pinned source match: '+selector)
        selected.update(matches)
    scope={'selectors':selectors,'paths':sorted(selected),'excluded_count':len(paths)-len(selected),'note':'User-selected reporting scope, not authorization to access other systems. Source reads are not semantic audit coverage.'}
    store.set_meta('audit_scope',scope)
    store.event('research.scope',files=len(selected),excluded=scope['excluded_count'])
    return scope


def merge_intervals(spans):
    result=[]
    for a,b in sorted(spans):
        if result and a<=result[-1][1]+1:result[-1][1]=max(b,result[-1][1])
        else:result.append([a,b])
    return result


def coverage(store,manifest,ids,index=None):
    scope=store.meta('audit_scope')
    selected=set(scope['paths']) if scope is not None else None
    files={n:e for n,e in manifest.items() if n.endswith(SOURCE_SUFFIXES) and (selected is None or n in selected)}
    spans={};reads=0;cache={}
    for eid in set(ids):
        try:
            e=store.evidence(eid)
            if e.kind!='source' or e.meta.get('project_history'):continue
            name=e.meta.get('path');entry=files.get(name)
            if not entry or e.meta.get('file_sha')!=entry['sha']:continue
            a,b=e.meta.get('start'),e.meta.get('end')
            if type(a)!=int or type(b)!=int or not 1<=a<=b:continue
            raw=store.get(e.artifact)
            if name not in cache:cache[name]=store.get(entry['sha']).decode('utf-8').splitlines(keepends=True)
            lines=cache[name]
            if b>len(lines) or not raw.strip() or ''.join(lines[a-1:b]).encode()!=raw:continue
            spans.setdefault(name,[]).append((a,b));reads+=1
        except (KeyError,ValueError,OSError,UnicodeError,RuntimeError):continue
    rows=[];total=observed=0;full=0
    for name,entry in sorted(files.items()):
        raw=store.get(entry['sha'])
        try:n=len(cache[name]) if name in cache else len(raw.decode('utf-8').splitlines())
        except UnicodeError:n=raw.count(b'\n')+int(bool(raw) and not raw.endswith(b'\n'))
        union=merge_intervals(spans.get(name,[]));seen=sum(b-a+1 for a,b in union)
        rows.append({'path':name,'sha':entry['sha'],'lines':n,'observed_lines':seen,'observed_ranges':union,'read_observed':seen>0,'fully_read':bool(n and seen==n)})
        total+=n;observed+=seen;full+=int(bool(n and seen==n))
    declarations=[]
    if index:
        for s in index['symbols']:
            if s['path'] not in files or s['kind'] not in ('FunctionDefinition','ModifierDefinition','function','modifier','constructor','receive','fallback'):continue
            a=s['line'];b=s.get('end_line');union=merge_intervals(spans.get(s['path'],[]))
            declarations.append({'id':s['id'],'entry_line_observed':any(x<=a<=y for x,y in union),'range_observed':bool(b is not None and any(x<=a<=b<=y for x,y in union)),'range_known':b is not None})
    return {'observed_baseline_files':sum(r['read_observed'] for r in rows),'fully_read_files':full,'solidity_files':sum(n.endswith('.sol') for n in files),'source_files':len(rows),'observed_lines':observed,'total_lines':total,'valid_source_reads':reads,'excluded_source_files':scope['excluded_count'] if scope else 0,'declaration_entry_lines_observed':sum(d['entry_line_observed'] for d in declarations),'declarations_indexed':len(declarations),'full_declaration_ranges_observed':sum(d['range_observed'] for d in declarations),'note':'Physical source spans only. Reading source is not proof of semantic review, complete audit, or safety. Historical and modified-file observations do not count.','files':rows}


def broad_audit(cfg,task):
    if cfg.cartridge not in ('security','solidity'):return False
    return cfg.security.full_review or bool(re.search(r'\b(?:audit|vulnerabilit(?:y|ies)|security review|bug bounty|find (?:a )?bugs?|hunt for (?:bugs|flaws))\b',task,re.I))
