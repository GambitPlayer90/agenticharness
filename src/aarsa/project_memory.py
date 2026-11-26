"""Conversation-linked, project-scoped historical records.

No global project search, no cross-project imports, no implicit grants for blind
workers. History is immutable data, never a current verification oracle. Only
previously recorded source excerpts still inside the authorized source inventory
are importable. Other records are bounded summaries, not replayable authority.
"""
from __future__ import annotations
import re
from pathlib import Path
from .store import Store,digest

SESSION_ID=re.compile(r'[0-9a-f]{32}\Z')
EVIDENCE_ID=re.compile(r'E-[0-9a-f]{32}\Z')
MAX_SESSIONS=16
MAX_RECORDS=2048
MAX_CLAIMS=256
MAX_IMPORTED_BYTES=16_000_000


def pin_catalog(store,previous,root):
    records={};claims=[];research_records=[];origins=[];seen=set();current=store.meta('baseline',{})
    ident=(previous or {}).get('session') if isinstance(previous,dict) else None
    home=store.path.parent
    while isinstance(ident,str) and SESSION_ID.fullmatch(ident) and ident not in seen and len(seen)<MAX_SESSIONS:
        seen.add(ident);path=home/ident
        if path.is_symlink() or not (path/'session.sqlite').is_file() or (path/'session.sqlite').is_symlink():break
        src=None
        try:
            src=Store(path,readonly=True);info=src.info()
            if Path(info['root']).resolve()!=root.resolve() or src.meta('execution','investigation')!='investigation':break
            # A prior session must be linked by the controller, not by model input.
            # Do not copy unrelated tool output or credentials from earlier runs.
            origins.append(ident)
            for e in src.all_evidence():
                if len(records)>=MAX_RECORDS:break
                if not EVIDENCE_ID.fullmatch(e.id) or e.kind!='source' or e.meta.get('path') not in current:continue
                if e.meta.get('start',0)>e.meta.get('end',-1):continue
                records.setdefault(e.id,{'id':e.id,'session':ident,'source':e.source[:500],'path':e.meta['path'],'file_sha':e.meta.get('file_sha'),'artifact':e.artifact,'kind':'source','same_file_version':current[e.meta['path']]['sha']==e.meta.get('file_sha')})
            for c in src.candidates():
                if len(claims)>=MAX_CLAIMS:break
                for h in c.hypotheses[:24]:
                    if len(claims)>=MAX_CLAIMS:break
                    claims.append({'session':ident,'claim':h.claim[:1000],'id':h.id,'status':'historical worker-reported '+h.status,'evidence':[e for e in h.evidence if e in records][:8]})
            # Linked research records are summaries, not transferable validation.
            from .property_lab import rows as research_rows
            for row in research_rows(src,{e.id for e in src.all_evidence() if e.kind=='research_record'}):
                if len(research_records)>=MAX_CLAIMS:break
                spans=row.get('source_spans',[])
                if not spans or any(x.get('path') not in current for x in spans):continue
                research_records.append({'session':ident,'id':row['id'],'kind':row['kind'],'title':row['title'][:180],
                    'details':{k:v[:600] for k,v in row.get('details',{}).items()},'source_spans':spans[:6],
                    'same_source_versions':all(current[x['path']]['sha']==x.get('sha') for x in spans),
                    'authority':'historical model interpretation; re-read current source'})
            prev=src.meta('last_investigation') or {};ident=prev.get('session') if isinstance(prev,dict) else None
        except (OSError,ValueError,RuntimeError,KeyError,TypeError):break
        finally:
            if src:src.close()
    catalog={'origins':origins,'records':list(records.values()),'claims':claims,'research_records':research_records,'note':'Historical navigation only. Re-read current source before relying on a claim. Prior commands are not replayed.'}
    store.set_meta('project_memory',catalog)
    if origins:store.event('research.history_linked',sessions=len(origins),observations=len(records),claims=len(claims))
    return catalog


def retrieve(runner,ident):
    if not runner.project_history:raise PermissionError('Historical project memory is not available to this trajectory.')
    entry=next((r for r in runner.store.meta('project_memory',{}).get('records',[]) if r['id']==ident),None)
    if not entry:raise PermissionError('Evidence outside this trajectory and its authorized project history.')
    # Lazy retrieval keeps fresh snapshots small. A previously fetched record is
    # copied into the current artifact store so portable exports remain useful.
    aliases=runner.store.meta('project_history_aliases',{})
    existing=aliases.get(ident)
    if existing:
        e=runner.store.evidence(existing);runner.allowed.add(e.id);return e
    path=runner.store.path.parent/entry['session']
    if path.is_symlink() or (path/'session.sqlite').is_symlink():raise PermissionError('Historical session symlink refused')
    src=Store(path,readonly=True)
    try:
        if Path(src.info()['root']).resolve()!=Path(runner.store.info()['root']).resolve():raise PermissionError('Historical project mismatch')
        old=src.evidence(ident)
        if old.kind!='source' or old.artifact!=entry['artifact'] or old.meta.get('path')!=entry['path'] or old.meta.get('file_sha')!=entry['file_sha']:raise ValueError('Historical record changed')
        current=runner.workspace.baseline()
        if entry['path'] not in current:raise PermissionError('Historical path outside current project inventory')
        raw=src.get(old.artifact)
        full=src.get(old.meta['file_sha']);a,b=old.meta['start'],old.meta['end'];lines=full.decode().splitlines(keepends=True)
        if not 1<=a<=b<=len(lines) or not raw.strip() or ''.join(lines[a-1:b]).encode()!=raw:raise ValueError('Historical source slice invalid')
        total=runner.store.meta('project_history_bytes',0)
        if total+len(raw)>MAX_IMPORTED_BYTES:raise ValueError('Historical retrieval byte cap reached; re-read current source instead')
        e=runner.store.observe(runner.worker,'project_history',old.source,raw,project_history=True,origin_session=entry['session'],original_id=ident,original_kind='source',path=entry['path'],file_sha=entry['file_sha'],same_file_version=current[entry['path']]['sha']==entry['file_sha'],applicability='historical; re-read current source')
        aliases[ident]=e.id;runner.store.set_meta('project_history_aliases',aliases);runner.store.set_meta('project_history_bytes',total+len(raw));runner.allowed.add(e.id)
        return e
    finally:src.close()
