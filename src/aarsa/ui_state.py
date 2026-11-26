"""Presentation read models. All filesystem and SQLite work is done off the UI loop."""
from __future__ import annotations
import json
import sqlite3
from pathlib import Path
from .store import Store
from .config import Config
from .workspace import check_project,ignored,Workspace
from .dashboard import safe_text

COMMAND_HELP={
'/approvals':'Review pending interactive tool approvals','/approve':'Allow a pending operation once or for this session','/deny':'Deny a pending operation',
'/study':'Load, preflight, run or inspect a pinned research plan',
'/semantics':'Inspect compiler-bound security surfaces and investigation targets',
'/findings':'Browse source-linked finding candidates and paired reproductions',
'/review_v8':'Inspect source-linked hypothesis inventory',
'/audit':'Start a property-driven local security review with pinned source scope',
'/properties':'Browse research properties, assumptions, state and trace observations',
'/continue':'Extend a paused primary task or investigation (extra calls tokens seconds)','/research':'Show cached source index for current investigation','/tools':'Find installed development and audit tools','/web':'Ask the primary agent to search the web','/fetch':'Fetch and read public document URLs','/web-config':'Configure Brave or SearXNG','/bash':'Run explicitly permitted shell command in checkout','/help':'Browse keyboard shortcuts and commands','/provider':'Configure custom endpoint (URL, model, key)','/providers':'Choose or test a saved provider','/model':'Set model ID','/effort':'Set supported reasoning effort','/mode':'Select compute strategy','/rsa':'Configure N K T [BLIND]','/budget':'Set call, token and time ceilings','/chat':'Send a normal tool-capable message','/agent':'Run a single tool-capable agent','/investigate':'Run an RSA investigation','/workspace':'Choose authorized project directory','/sessions':'Search and open previous sessions','/new':'Start a new conversation','/resume':'Resume paused, blocked or interrupted session','/branch':'Branch current session','/skills':'Browse installed agent skills','/agents':'Browse population workers','/genealogy':'Explore parent/child relationships','/hypotheses':'Browse hypotheses and counterevidence','/evidence':'Browse observations and artifacts','/verification':'Inspect review and oracle outcomes','/stats':'Inspect compute usage','/status':'Inspect current session','/events':'Browse latest committed events','/candidate':'Inspect candidate','/artifact':'Inspect artifact by hash','/result':'View selected result','/diff':'Review selected workspace changes','/apply':'Confirm and apply selected patch','/permissions':'View or change next-task permissions','/verify':'Start verification investigation','/cartridge':'Select legacy domain module name','/domain':'Select specialized domain module','/policy':'Choose classic, Bayesian, contextual or portfolio allocation','/jobs':'Search managed jobs, experiments and terminal sessions','/compute':'Inspect recorded allocation and budget','/calibration':'Inspect labelled policy outcomes and calibration','/archive':'Browse behavior-based investigation archive','/coverage':'Inspect audit coverage and limitations','/export':'Export complete sensitive session bundle','/steer':'Explicitly steer active investigation','/stop':'Interrupt active run','/queue':'Queue next message; /queue clear clears','/dashboard':'Toggle expanded RSA panel','/activity':'Browse tool activity and research milestones','/search':'Search displayed transcript','/history':'Browse older transcript pages','/theme':'Choose dark, light or native theme','/doctor':'Check local configuration and dependencies','/editor':'Edit current draft in external editor','/quit':'Stop and exit'}

def read_events(path,after,first=False):
    try:
        s=Store(path,readonly=True)
        try:
            batch=s.events(after,limit=256)
            info=s.info() if first else None
            # Usage aggregate only when there is activity.
            usage=s.usage() if batch or first else None
            return batch,usage,info
        finally:s.close()
    except sqlite3.OperationalError:return [],None,None

def sessions(home,limit=1000):
    items=[]
    for path in sorted(Path(home).glob('*'),key=lambda p:p.stat().st_mtime,reverse=True):
        if len(items)>=limit:break
        if len(path.name)!=32 or not (path/'session.sqlite').is_file() or path.is_symlink():continue
        try:
            s=Store(path,readonly=True)
            try:
                info=s.info();items.append({k:info[k] for k in ('id','task','root','created','status')}|{'execution':s.meta('execution','investigation')})
            finally:s.close()
        except (OSError,ValueError,sqlite3.Error):continue
    return items

def session_view(home,ident):
    if len(ident)!=32 or any(c not in '0123456789abcdef' for c in ident):raise ValueError('Invalid session ID')
    s=Store(Path(home)/ident,readonly=True)
    try:return s.info(),s.meta('history',[]),s.meta('execution','investigation')
    finally:s.close()

def project_files(root,config,limit=5000):
    import os
    try:root=check_project(root)
    except ValueError:return []
    except RuntimeError:return []
    result=[]
    for base,dirs,files in os.walk(root,followlinks=False):
        b=Path(base);dirs[:]=sorted(d for d in dirs if not (b/d).is_symlink() and not ignored((b/d).relative_to(root),config.tools.ignore))
        for f in sorted(files):
            path=b/f;rel=path.relative_to(root)
            if not path.is_symlink() and path.is_file() and not ignored(rel,config.tools.ignore):result.append(rel.as_posix())
            if len(result)>=limit:return result
    return result

def apply_patch(home,ident,candidate=None):
    from .engine import open_session
    s=open_session(home,ident)
    try:
        info=s.info();c=s.candidate(candidate or (info['result'] or {}).get('selected',''))
        if info['status']!='complete' or not c.changes:raise ValueError('Only completed candidates with changes may be applied')
        cfg=Config.model_validate(info['config']);root=check_project(Path(info['root']))
        with s.lock():Workspace(s,cfg.tools).apply(root,c.changes);s.event('workspace.applied',candidate=c.id)
        return f'Applied candidate {c.id} to {root} after baseline conflict checks.'
    finally:s.close()

# Human-readable projections, not raw JSON. IDs retained for precise drill-down.
def rows_for(kind,data):
    if not isinstance(data,list):return []
    out=[]
    if kind in ('agents','genealogy'):
        for d in data:
            ident=d.get('worker','?');parents=d.get('parents',[]);g=d.get('generation','?');slot=d.get('slot',0)
            title=f'G{g} · A{slot+1:02} · {d.get("status","unknown")}'+(' · blind' if d.get('blind') else '')
            desc=f'{ident}\nParents: '+(', '.join(parents) if parents else 'Independent')
            if d.get('focus'):desc+='\nFocus: '+d['focus']
            if d.get('error'):desc+='\nError: '+d['error']
            out.append((ident,title,desc))
    elif kind in ('properties','findings'):
        for d in data:
            if kind=='findings' and 'security_gates' in d or kind=='findings' and 'gates' in d:
                gates=d.get('security_gates') or d.get('gates',{})
                replay=gates.get('independent_replays',{})
                detail=[d.get('id','?'),d.get('property') or d.get('claim',''),f"State: {d.get('status','unknown')}",
                    f"Materialization: {bool(gates.get('materialization'))}",f"Witness: {bool(gates.get('witness'))}",
                    f"Causal control: {bool(gates.get('causal_control'))}",
                    f"Independent replays: {replay.get('observed',0)}/{replay.get('required',0)}",
                    f"Impact: {bool(gates.get('impact'))}",f"Fresh review: {bool(gates.get('fresh_review'))}",
                    d.get('authority','host-derived evidence state')]
                out.append((d.get('id','?'),f"{d.get('status','unknown')} · {d.get('property') or d.get('claim','untitled')}", '\n'.join(detail)));continue
            detail=[d['id'],d['authority'],f"Baseline: {d['baseline']}",* (f"{k}: {v}" for k,v in d.get('details',{}).items())]
            detail += [f"Source: {x['path']}:{x['start']}-{x['end']} ({x['id']})" for x in d.get('source_spans',[])]
            if d.get('relation'):detail.append('Relation: '+json.dumps(d['relation'],ensure_ascii=False))
            if d.get('observation'):detail.append('Trace observation: '+json.dumps(d['observation'],ensure_ascii=False)+'\nCommand evidence: '+d['command'])
            for exp in d.get('executions',[]):detail.append(f"Command {exp['id']} ({exp.get('role','observation')}): exit={exp['exit_code']} · timeout={exp['timed_out']} · truncated={exp['truncated']}")
            if d.get('control_distinct') is not None:detail.append('Paired stdout artifacts distinct: '+str(d['control_distinct']))
            if d.get('related'):detail.append('Related: '+', '.join(d['related']))
            if d.get('supersedes'):detail.append('Supersedes: '+d['supersedes'])
            detail.append('Contributors: '+', '.join(d.get('contributors',[])))
            detail.append('Record IDs: '+', '.join(d.get('record_ids',[])))
            out.append((d['id'],f"{d['kind']} · {d['title']}",'\n'.join(detail)))
    elif kind=='evidence':
        for d in data:out.append((d['id'],f'{d["kind"]} · {d["source"]}',f'{d["id"]}\nWorker: {d["worker"]}\nSHA-256: {d["artifact"]}'))
    elif kind=='protocol':
        for d in data:
            out.append((d['id'],f"{d.get('kind','fragment')} · {d.get('subject','')}",
                '\n'.join([d['id'],d.get('statement',''),'Evidence: '+', '.join(d.get('evidence',[])),f"Uncertainty: {d.get('uncertainty','?')}"])))
    elif kind=='experiments':
        for d in data:
            title=f"{d.get('kind','experiment')} · {d.get('role',d.get('campaign',''))}"
            detail='\n'.join(f'{k}: {v}' for k,v in d.items() if k not in ('created',))
            out.append((d.get('id','?'),title,detail))
    elif kind=='hypotheses':
        for c in data:
            if 'candidate' not in c:
                gates=c.get('gates',{});replay=gates.get('independent_replays',{})
                detail='\n'.join([c.get('property',''),f"Worker: {c.get('worker','?')}",f"State: {c.get('status','unknown')}",
                    'Evidence: '+', '.join(c.get('evidence',[])),f"Control: {bool(gates.get('causal_control'))}",
                    f"Replays: {replay.get('observed',0)}/{replay.get('required',0)}",c.get('authority','')])
                out.append((c.get('id','?'),f"{c.get('status','unknown')} · {c.get('property','')}",detail));continue
            for idx,h in enumerate(c['hypotheses']):
                detail='\n'.join([h['claim'],f'Candidate: {c["candidate"]}',f'Status: {h["status"]}','Evidence: '+', '.join(h['evidence']),'Counterevidence: '+', '.join(h['counterevidence']),'Assumptions: '+'; '.join(h['assumptions']),'Questions: '+'; '.join(h['questions'])]);out.append((c['candidate'],f'{h["status"]} · {h["claim"]}',detail))
            for claim in c['rejected']:out.append((c['candidate'],'rejected · '+claim,'Candidate: '+c['candidate']+'\n'+claim))
    elif kind=='verification':
        for r in data:
            detail='\n'.join([r.get('critique',''),'Disputed: '+'; '.join(r.get('disputed',[])),'Experiments: '+'; '.join(r.get('experiments',[])),*('Check: '+str(c.get('argv',c.get('id',''))) + ' · '+str(c.get('exit_code',c.get('passed',''))) for c in r.get('checks',[]))]);out.append((r['candidate'],f'{r["candidate"]} · integrity {r["integrity_status"]} · oracle {r["oracle_status"]}',detail))
    elif kind=='jobs':
        for d in data:
            ident=str(d.get('id','?')); status=str(d.get('status','unknown')); label=str(d.get('tool') or d.get('kind') or 'job')
            detail=[f"ID: {ident}",f"Owner: {d.get('worker','?')}",f"Status: {status}"]
            for k in ('result','exit_code','timed_out','truncated','elapsed','command','evidence','campaign','property','plan_id','error','replay_of'):
                if d.get(k) is not None:detail.append(f"{k.replace('_',' ').title()}: {d[k]}")
            if d.get('arguments') or d.get('argv'):detail.append('Arguments: '+json.dumps(d.get('arguments') or d.get('argv'),ensure_ascii=False))
            if d.get('details'):
                detail.append('Tool observations: '+json.dumps(d['details'],ensure_ascii=False,indent=2))
            if d.get('limitation'):detail.append(d['limitation'])
            out.append((ident,f"{label} · {status} · {ident[:8]}",'\n'.join(detail)))
    elif kind=='approvals':
        for d in data:
            detail='\n'.join([f"ID: {d.get('id','?')}",f"Worker: {d.get('worker','?')}",
                f"Tool: {d.get('tool','?')}",f"Status: {d.get('status','?')}",
                f"Scope: {d.get('scope','?')}",f"Detail: {d.get('detail','')}",
                "Use /approve ID once, /approve ID session, or /deny ID."])
            out.append((d.get('id','?'),f"{d.get('status','?')} · {d.get('tool','?')} · {d.get('id','')[:10]}",detail))
    elif kind=='events':
        for d in data:out.append((str(d['seq']),f'{d["seq"]} · {d["kind"]}', '\n'.join(f'{k}: {v}' for k,v in d['data'].items())))
    return out
