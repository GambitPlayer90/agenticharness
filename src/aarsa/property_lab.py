"""Property-driven review ledger for authorized local research.

Records are immutable, trajectory-scoped interpretations, NOT observations or
proof. A relation check evaluates a bounded, explicitly supplied local trace;
it does not generate transactions, search for profitable inputs, or contact a
chain. The original source, command and trace artifacts remain retrievable.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from fractions import Fraction
from typing import Literal

from pydantic import Field, StrictStr
from .config import Model
from .store import digest, dumps

KINDS = {
    'property': ('statement', 'specification', 'conditions', 'units'),
    'assumption': ('statement', 'basis', 'conditions', 'uncertainty'),
    'state': ('state', 'entry', 'exit', 'observers', 'conditions'),
    'authority': ('authority', 'acquisition', 'permissions', 'constraints'),
    'conversion': ('operation', 'input_units', 'output_units', 'rounding', 'specification'),
    'interaction': ('primitive', 'behavior', 'bounds', 'conditions'),
    'reference': ('implementation', 'expected_behavior', 'difference', 'conditions'),
    'experiment_plan': ('property', 'method', 'expected', 'control', 'limitations'),
    'experiment_observation': ('property', 'method', 'observed', 'control', 'limitations'),
    'observation': ('observation', 'interpretation', 'limitations'),
    'finding': ('root_cause', 'preconditions', 'impact', 'affected_state', 'uncertainty'),
    'reproduction': ('finding', 'method', 'positive_control', 'negative_control', 'observed', 'limitations'),
}
OPERATORS = ('equal','le','ge','monotone_up','monotone_down','sum_le','sum_equal','series_equal','series_le','series_ge','delta_equal')
MAX_RECORDS = 256
MAX_TRACE_BYTES = 64_000
MAX_SERIES = 128
IDENT = re.compile(r'E-[0-9a-f]{32}\Z')
FIELD = re.compile(r'[A-Za-z_][A-Za-z0-9_.-]{0,63}\Z')
NUM = re.compile(r'[+-]?[0-9]{1,128}(?:\.[0-9]{1,128}|/[0-9]{1,128})?\Z')

class Relation(Model):
    operator: Literal['equal','le','ge','monotone_up','monotone_down','sum_le','sum_equal','series_equal','series_le','series_ge','delta_equal']
    left: StrictStr = Field(min_length=1,max_length=64)
    right: StrictStr | None = Field(None,max_length=64)

class Draft(Model):
    kind: Literal['property','assumption','state','authority','conversion','interaction','reference','experiment_plan','experiment_observation','observation','finding','reproduction']
    title: StrictStr = Field(min_length=1,max_length=180)
    details: dict[str,StrictStr]
    evidence: list[StrictStr] = Field(default_factory=list,max_length=12)
    related: list[StrictStr] = Field(default_factory=list,max_length=12)
    commands: list[StrictStr] = Field(default_factory=list,max_length=8)
    supersedes: StrictStr | None = None
    relation: Relation | None = None

GUIDANCE = '''Use property-driven, state-shaped research rather than a checklist or a count of inspected files. Work only within the authorized local project. Separate documented behavior, inferred obligations, and observed behavior. Preserve explicit assumptions and their uncertainty, value conversions with units and rounding, authority acquisition/constraints, intermediate states and their observers, repeated/atomic interaction semantics and their stated bounds, and differences from supplied reference implementations. Treat assertions about negligible errors or conservation as claims needing a justified specification, not facts. Derive protocol-specific properties before judging their validity: accounting conservation, roundtrip consistency, monotonicity, and boundary behavior are candidates, not universal rules. Account for intended yield, rewards, fees and authorized discretion. Record source-linked research using research_record, and record test plans with a named property, expected result, control, and limitations. A finding record is a source-linked root-cause hypothesis, never a verdict. A reproduction record requires two complete local command observations in order: positive reproduction, then negative control; preserve both outputs and limitations. Use existing permitted local tests for validation and record command-backed experiment_observation records, including failures and controls. property_check can check an explicit relation on a recorded local JSON trace without generating inputs. A passing trace is not a proof; a violating trace is an observation requiring interpretation and independent validation. Never promote a model-written record or agreement into proof. Preserve negative results and minority observations; do not mark an untested assumption refuted. Recombine complementary source-grounded fragments only when they materially clarify an unresolved property; distinguish different versions and conditions. No live transactions, real funds, or interaction with third-party deployments. Report concrete local observations, uncertainty and validation limits. Do not require all record categories for every narrow task.'''


def _read(store, ident):
    e=store.evidence(ident)
    if e.kind not in ('research_record','property_check'):
        raise ValueError('not a research record or trace check')
    body=json.loads(store.get(e.artifact))
    if not isinstance(body,dict) or body.get('kind') not in (*KINDS,'trace_check') or not isinstance(body.get('title'),str) or not isinstance(body.get('fingerprint'),str) or not re.fullmatch(r'[0-9a-f]{64}',body['fingerprint']):
        raise ValueError('invalid persisted research record')
    if e.meta.get('record_kind')!=body['kind'] or e.meta.get('fingerprint')!=body['fingerprint'] or e.meta.get('baseline_sha')!=body.get('baseline'):
        raise ValueError('research metadata mismatch')
    return e,body


def _source(store, manifest, ident):
    """Validate an exact nonempty source span against the immutable baseline."""
    try:
        e=store.evidence(ident);m=e.meta;path=m.get('path');entry=manifest.get(path)
        if e.kind!='source' or not entry or entry['sha']!=m.get('file_sha'):
            return None
        a,b=m.get('start'),m.get('end');lines=store.get(entry['sha']).decode().splitlines(keepends=True)
        if type(a)!=int or type(b)!=int or not 1<=a<=b<=len(lines):return None
        raw=store.get(e.artifact)
        if not raw.strip() or raw!=''.join(lines[a-1:b]).encode():return None
        return {'id':ident,'path':path,'sha':entry['sha'],'start':a,'end':b}
    except (KeyError,ValueError,OSError,UnicodeError,RuntimeError,TypeError):return None


def _authorized(runner, ident):
    if not isinstance(ident,str) or not IDENT.fullmatch(ident) or ident not in runner.allowed:
        raise PermissionError('record/evidence ID is outside this trajectory')
    return runner.store.evidence(ident)


def _validate_relation(rel):
    if not FIELD.fullmatch(rel.left) or (rel.right is not None and not FIELD.fullmatch(rel.right)):
        raise ValueError('relation fields must be exact JSON field names')
    unary=rel.operator.startswith('monotone_')
    if unary!=(rel.right is None):raise ValueError('monotone operators take left only; binary operators require right')
    if not unary and rel.left==rel.right:raise ValueError('relation fields must be distinct')


def _baseline(store, manifest):return digest(dumps(manifest).encode())


def rows(store, ids):
    """Only caller-authorized IDs; no ambient access to siblings or history."""
    out=[]
    for ident in sorted(set(ids)):
        try:
            e,d=_read(store,ident)
            out.append(d|{'id':e.id,'worker':e.worker})
        except (KeyError,ValueError,RuntimeError,OSError,TypeError,RecursionError):continue
    return out


async def record(runner,args):
    draft=Draft.model_validate(args); manifest=runner.workspace.baseline(); baseline=_baseline(runner.store,manifest)
    if set(draft.details)!=set(KINDS[draft.kind]):
        raise ValueError('required details for '+draft.kind+': '+', '.join(KINDS[draft.kind]))
    if not draft.title.strip() or any(not v.strip() or len(v)>1200 for v in draft.details.values()):
        raise ValueError('title and detail values must be nonempty; detail cap 1200 characters')
    if draft.relation:
        if draft.kind!='property':raise ValueError('only a property may declare a relation')
        _validate_relation(draft.relation)
    links=list(dict.fromkeys(draft.evidence)); related=list(dict.fromkeys(draft.related)); spans=[]
    for ident in links:
        e=_authorized(runner,ident)
        # Derived summaries and historical records cannot masquerade as source.
        if e.kind!='source':raise ValueError('record evidence must be exact pinned source reads; use related for records/checks')
        span=_source(runner.store,manifest,ident)
        if span is None:raise ValueError('record cites empty, modified, or incompatible source; re-read baseline')
        spans.append(span)
    for ident in related:
        _authorized(runner,ident);_,linked_record=_read(runner.store,ident)
        if linked_record.get('baseline')!=baseline:raise ValueError('related record is from another baseline')
    if draft.kind in ('experiment_plan','experiment_observation'):
        ident=draft.details['property'];_authorized(runner,ident);_,p=_read(runner.store,ident)
        if p.get('kind')!='property' or p.get('baseline')!=baseline:raise ValueError('experiment requires a current property record ID')
        if ident not in related:related.append(ident)
    if draft.kind=='finding' and not spans:
        raise ValueError('finding requires exact pinned source evidence')
    if draft.kind=='reproduction':
        finding=draft.details['finding'];_authorized(runner,finding);_,f=_read(runner.store,finding)
        if f.get('kind')!='finding' or f.get('baseline')!=baseline:raise ValueError('reproduction requires a current finding record ID')
        if finding not in related:related.append(finding)
    executions=[]
    if draft.commands and draft.kind not in ('experiment_observation','reproduction'):raise ValueError('only experiment_observation and reproduction records link commands')
    if draft.kind in ('experiment_observation','reproduction'):
        if not draft.commands:raise ValueError('experiment observation requires actual command evidence')
        if draft.kind=='reproduction' and (len(draft.commands)!=2 or draft.commands[0]==draft.commands[1]):
            raise ValueError('reproduction requires two distinct commands ordered positive then negative control')
        state=runner.workspace.state_hash(runner.root)
        for index,ident in enumerate(dict.fromkeys(draft.commands)):
            command=_authorized(runner,ident)
            m=command.meta
            if command.kind!='command' or m.get('baseline_sha')!=baseline or state not in (m.get('state_before'),m.get('state_after')):
                raise ValueError('experiment command is not from the current checkout state')
            validate_command(runner.store,command)
            executions.append({'id':ident,'role':('positive' if index==0 else 'negative') if draft.kind=='reproduction' else 'observation','state_before':m.get('state_before'),'state_after':m.get('state_after'),
                'exit_code':m.get('exit_code'),'timed_out':bool(m.get('timed_out')),'truncated':bool(m.get('truncated')),
                'stdout_artifact':m['stdout_artifact'],'stderr_artifact':m['stderr_artifact'],
                'completed':type(m.get('exit_code')) is int and not m.get('timed_out') and not m.get('truncated')})
    if draft.supersedes:
        _authorized(runner,draft.supersedes);_,old=_read(runner.store,draft.supersedes)
        if old.get('kind')!=draft.kind or old.get('baseline')!=baseline:raise ValueError('revision must supersede a same-kind current-baseline record')
    body={'kind':draft.kind,'title':draft.title.strip(),'details':draft.details,'relation':draft.relation.model_dump() if draft.relation else None,
          'source_spans':spans,'executions':executions,'related':related,'supersedes':draft.supersedes,'baseline':baseline,'authority':'model-proposed interpretation; not proof'}
    if draft.kind=='reproduction':
        body['control_distinct']=executions[0]['stdout_artifact']!=executions[1]['stdout_artifact']
        body['authority']='paired local command observations; not independent validation, exploitability proof or production impact'
    # Include versions and exact source coordinates, but not random observation IDs,
    # in the content identity. Preserve independent worker observations separately.
    body['fingerprint']=digest(dumps({k:v for k,v in body.items() if k not in ('source_spans','related','supersedes','executions')}|{'spans':sorted({(x['path'],x['sha'],x['start'],x['end']) for x in spans}),'executions':[{k:v for k,v in x.items() if k!='id'} for x in executions]}).encode())
    if len(dumps(body).encode())>24000:raise ValueError('research record exceeds byte bound')
    known=rows(runner.store,runner.allowed)
    for old in known:
        if old.get('fingerprint')==body['fingerprint'] and old.get('related')==related and old.get('supersedes')==draft.supersedes and old.get('executions',[])==executions:
            e=runner.store.evidence(old['id']);return {'id':e.id,'artifact':e.artifact,'kind':e.kind,'source':e.source,'meta':e.meta}
    if sum(x['worker']==runner.worker for x in known)>=MAX_RECORDS:raise ValueError('trajectory research record limit reached')
    out=runner.observe('research_record',draft.kind+': '+body['title'],dumps(body).encode(),baseline_sha=baseline,record_kind=draft.kind,fingerprint=body['fingerprint'])
    runner.store.event('research.recorded',worker=runner.worker,id=out['id'],kind=draft.kind,title=body['title'],source_spans=len(spans))
    return out


def _numeric(v):
    if type(v) is int:
        if v.bit_length()>512:raise ValueError('integer exceeds trace bound')
        return Fraction(v)
    if not isinstance(v,str) or not NUM.fullmatch(v):raise ValueError('trace values must be bounded integers, decimal strings or fraction strings')
    try:return Fraction(v)
    except ZeroDivisionError as exc:raise ValueError('zero denominator') from exc


def _values(data,key):
    if key not in data:raise ValueError('missing trace field: '+key)
    return data[key]


def _series(value):
    if not isinstance(value,list) or not 1<=len(value)<=MAX_SERIES:raise ValueError('expected bounded nonempty trace series')
    return [_numeric(x) for x in value]


def evaluate_relation(relation,data):
    """Pure, deterministic relation evaluator; never evals model expressions."""
    rel=Relation.model_validate(relation);_validate_relation(rel)
    if not isinstance(data,dict):raise ValueError('trace must be a JSON object')
    l=_values(data,rel.left);op=rel.operator
    if op.startswith('monotone_'):
        values=_series(l)
        if len(values)<2:raise ValueError('monotonicity requires at least two samples')
        failures=[i+1 for i,(a,b) in enumerate(zip(values,values[1:])) if (b<a if op=='monotone_up' else b>a)]
        return {'holds':not failures,'samples':len(values),'violating_transitions':failures}
    if op.startswith('series_') or op=='delta_equal':
        left,right=_series(l),_series(_values(data,rel.right))
        if len(left)!=len(right):raise ValueError('trace series must have equal lengths')
        if op=='delta_equal':
            if len(left)<2:raise ValueError('delta equality requires at least two samples')
            left=[b-a for a,b in zip(left,left[1:])];right=[b-a for a,b in zip(right,right[1:])]
        compare=(lambda a,b:a<=b) if op=='series_le' else (lambda a,b:a>=b) if op=='series_ge' else (lambda a,b:a==b)
        failures=[i for i,(a,b) in enumerate(zip(left,right)) if not compare(a,b)]
        return {'holds':not failures,'samples':len(left),'violating_indices':failures}
    a=sum(_series(l),Fraction(0)) if op in ('sum_le','sum_equal') else _numeric(l);b=_numeric(_values(data,rel.right))
    holds=a==b if op in ('equal','sum_equal') else a>=b if op=='ge' else a<=b
    return {'holds':holds,'samples':1,'left':str(a),'right':str(b)}


def _strict_json(raw):
    def pairs(items):
        result={}
        for k,v in items:
            if k in result:raise ValueError('duplicate trace field')
            result[k]=v
        return result
    def forbidden(v):raise ValueError('floating-point and nonfinite trace values are forbidden; use exact decimal strings')
    return json.loads(raw,object_pairs_hook=pairs,parse_float=forbidden,parse_constant=forbidden)


def validate_command(store,command):
    """Reconcile captured output with command metadata before using it as data."""
    if command.kind!='command':raise ValueError('not a command observation')
    m=command.meta;record=json.loads(store.get(command.artifact))
    for key in ('stdout_artifact','stderr_artifact','exit_code','timed_out','truncated'):
        if key not in record or key not in m or record[key]!=m[key]:raise ValueError('command metadata mismatch: '+key)
    stdout=store.get(m['stdout_artifact']);stderr=store.get(m['stderr_artifact'])
    if record.get('stdout')!=stdout.decode(errors='replace') or record.get('stderr')!=stderr.decode(errors='replace'):
        raise ValueError('command output mismatch')
    return stdout


def validate_derived(store,e,manifest,authorized):
    """Integrity check for ledger links; not a semantic or experimental proof."""
    _,d=_read(store,e.id)
    if d.get('baseline')!=_baseline(store,manifest):raise ValueError('research record baseline mismatch')
    if d.get('kind')=='trace_check':
        if not all(x in authorized for x in (d.get('property'),d.get('command'))):raise ValueError('trace links outside candidate provenance')
        pe,prop=_read(store,d['property']);cmd=store.evidence(d['command']);raw=validate_command(store,cmd)
        if prop.get('kind')!='property' or not prop.get('source_spans'):raise ValueError('trace property is not source-linked')
        validate_derived(store,pe,manifest,authorized)
        if (prop.get('kind')!='property' or prop.get('fingerprint')!=d.get('property_fingerprint') or prop.get('relation')!=d.get('relation')
            or cmd.meta.get('baseline_sha')!=d['baseline'] or cmd.meta.get('state_before')!=d.get('state') or cmd.meta.get('state_after')!=d.get('state')
            or cmd.meta.get('exit_code')!=0 or cmd.meta.get('timed_out') or cmd.meta.get('truncated') or cmd.meta.get('stdout_artifact')!=d.get('trace_artifact')
            or len(raw)>MAX_TRACE_BYTES or evaluate_relation(d['relation'],_strict_json(raw))!=d.get('observation')):
            raise ValueError('trace calculation or provenance mismatch')
    else:
        for span in d.get('source_spans',[]):
            if span['id'] not in authorized or _source(store,manifest,span['id'])!=span:raise ValueError('research record source provenance mismatch')
        for ident in d.get('related',[])+([d['supersedes']] if d.get('supersedes') else []):
            if ident not in authorized:raise ValueError('research relation outside candidate provenance')
            _,linked=_read(store,ident)
            if linked.get('baseline')!=d['baseline']:raise ValueError('research relation baseline mismatch')
        for observation in d.get('executions',[]):
            ident=observation['id']
            if ident not in authorized:raise ValueError('experiment observation outside candidate provenance')
            cmd=store.evidence(ident);validate_command(store,cmd)
            completed=type(cmd.meta.get('exit_code')) is int and not cmd.meta.get('timed_out') and not cmd.meta.get('truncated')
            if cmd.meta.get('baseline_sha')!=d['baseline'] or observation.get('completed')!=completed or any(observation.get(k)!=cmd.meta.get(k) for k in ('state_before','state_after','exit_code','timed_out','truncated','stdout_artifact','stderr_artifact')):raise ValueError('experiment provenance mismatch')
    return d


async def check(runner,args):
    if set(args)!={'property','command'}:raise ValueError('property_check requires property and command evidence IDs')
    pid,cid=args['property'],args['command'];_authorized(runner,pid);cmd=_authorized(runner,cid)
    pe,p=_read(runner.store,pid);manifest=runner.workspace.baseline();baseline=_baseline(runner.store,manifest)
    if p.get('kind')!='property' or p.get('baseline')!=baseline or not p.get('relation') or not p.get('source_spans'):
        raise ValueError('check requires a current source-linked property with a declared relation')
    if cmd.kind!='command' or cmd.meta.get('baseline_sha')!=baseline or cmd.meta.get('exit_code')!=0 or cmd.meta.get('timed_out') or cmd.meta.get('truncated'):
        raise ValueError('check requires a successful, complete local command observation')
    validate_derived(runner.store,pe,manifest,runner.allowed)
    for span in p['source_spans']:
        path=runner.path(span['path'])
        if not path.is_file() or digest(path.read_bytes())!=span['sha']:
            raise ValueError('property source differs from the pinned source in this checkout')
    state=runner.workspace.state_hash(runner.root)
    if cmd.meta.get('state_before')!=state or cmd.meta.get('state_after')!=state:
        raise ValueError('trace command must match current unchanged checkout state')
    # This is a trace observation, not a trusted oracle. Candidate-generated
    # commands can print arbitrary data and must never establish certification.
    raw=validate_command(runner.store,cmd)
    if len(raw)>MAX_TRACE_BYTES:raise ValueError('trace exceeds size limit')
    data=_strict_json(raw);observed=evaluate_relation(p['relation'],data)
    body={'kind':'trace_check','title':p['title'],'property':pid,'property_fingerprint':p['fingerprint'],'command':cid,
          'trace_artifact':cmd.meta['stdout_artifact'],'baseline':baseline,'state':state,'relation':p['relation'],'observation':observed,
          'authority':'observed relation on supplied local trace only; not a proof, independent oracle or exploit validation'}
    body['fingerprint']=digest(dumps({k:v for k,v in body.items() if k not in ('property','command')}).encode())
    if len(dumps(body).encode())>24000:raise ValueError('research record exceeds byte bound')
    known=rows(runner.store,runner.allowed)
    for old in known:
        if old.get('fingerprint')==body['fingerprint'] and old.get('property')==pid and old.get('command')==cid:
            e=runner.store.evidence(old['id']);return {'id':e.id,'artifact':e.artifact,'kind':e.kind,'source':e.source,'meta':e.meta}
    if sum(x['worker']==runner.worker for x in known)>=MAX_RECORDS:raise ValueError('trajectory research record limit reached')
    out=runner.observe('property_check','trace check: '+p['title'],dumps(body).encode(),baseline_sha=baseline,state_sha=state,record_kind='trace_check',fingerprint=body['fingerprint'])
    runner.store.event('research.trace_checked',worker=runner.worker,id=out['id'],title=p['title'],holds=observed['holds'],samples=observed['samples'])
    return out


def summarize(store, ids, manifest):
    """Deduplicated knowledge, never a semantic coverage or certification score."""
    baseline=_baseline(store,manifest);ids=set(ids);all_rows=[]
    for r in rows(store,ids):
        if r.get('baseline')!=baseline:continue
        try:validate_derived(store,store.evidence(r['id']),manifest,ids)
        except (KeyError,ValueError,RuntimeError,OSError,TypeError,RecursionError):continue
        all_rows.append(r)
    distinct={}
    for r in all_rows:
        key=(r['fingerprint'],r['kind'],tuple(sorted(r.get('related',[]))),r.get('supersedes'))
        if key not in distinct:distinct[key]=r|{'contributors':[r['worker']],'record_ids':[r['id']]}
        else:
            distinct[key]['record_ids'].append(r['id'])
            if r['worker'] not in distinct[key]['contributors']:distinct[key]['contributors'].append(r['worker'])
    unique=list(distinct.values());counts=Counter(r['kind'] for r in unique)
    props=[r for r in unique if r['kind']=='property'];checks=[r for r in unique if r['kind']=='trace_check']
    findings=[r for r in unique if r['kind']=='finding'];reproductions=[r for r in unique if r['kind']=='reproduction']
    # Check outcomes are state-specific and may disagree. Never erase a violation
    # just because a later observation holds, or merge distinct property conditions.
    scope=store.meta('audit_scope')
    in_scope=set(scope['paths']) if scope is not None else set(manifest)
    linked={r['fingerprint'] for r in props if any(x['path'] in in_scope for x in r.get('source_spans',[]))}
    observed={r['property_fingerprint'] for r in checks}&linked
    planned={r.get('details',{}).get('property') for r in all_rows if r['kind']=='experiment_plan'}
    planned_fp={r['fingerprint'] for r in all_rows if r['kind']=='property' and r['id'] in planned}&linked
    completed_ids={r.get('details',{}).get('property') for r in all_rows if r['kind']=='experiment_observation' and any(x.get('completed') for x in r.get('executions',[]))}
    experiment_fp={r['fingerprint'] for r in all_rows if r['kind']=='property' and r['id'] in completed_ids}&linked
    evaluated=observed|experiment_fp
    reproduced={r.get('details',{}).get('finding') for r in reproductions if len(r.get('executions',[]))==2 and all(x.get('completed') for x in r['executions'])}
    finding_ids={r['id'] for r in findings}
    return {'counts':dict(counts),'records':len(unique),'source_linked_properties':len(linked),'properties_with_plan':len(planned_fp),
            'properties_with_trace':len(observed),'properties_with_completed_experiment':len(experiment_fp),'properties_with_observation':len(evaluated),'unobserved_properties':len(linked-evaluated),'trace_holds':sum(r['observation']['holds'] for r in checks),
            'trace_violations':sum(not r['observation']['holds'] for r in checks),
            'finding_candidates':len(findings),'findings_with_paired_reproduction':len(reproduced&finding_ids),'unreproduced_findings':len(finding_ids-reproduced),
            'note':'Model interpretations and bounded trace observations, not proofs, semantic coverage or audit certification. Trace checks may be candidate-generated and state-specific.',
            'rows':unique}


def fragments(store,ids,query,limit=6):
    """Compact, diverse, authorized record pointers for selective inheritance."""
    from .population import concepts
    target=concepts(query);entries=rows(store,ids);seen=set();out=[]
    entries.sort(key=lambda r:(bool(r.get('source_spans')),len(target&concepts(r['title'])),r['kind']=='property'),reverse=True)
    # Preserve different knowledge classes, then fill by relevance. No claim of
    # semantic equivalence: only exact record fingerprints are deduplicated.
    used=set()
    for diversity in (True,False):
        for r in entries:
            if r['fingerprint'] in seen or (diversity and r['kind'] in used):continue
            seen.add(r['fingerprint']);used.add(r['kind']);out.append({'id':r['id'],'kind':r['kind'],'title':r['title'],'source_spans':r.get('source_spans',[])[:2],'authority':r['authority'],'fingerprint':r['fingerprint'],'excerpt':str(next(iter(r.get('details',{}).values()),''))[:240]})
            if len(out)>=limit:return out
    return out


def completion_gaps(summary):
    gaps=[]
    if not summary['source_linked_properties']:gaps.append('No protocol-specific property linked to current pinned source.')
    elif summary['unobserved_properties']:gaps.append(f"{summary['unobserved_properties']} source-linked properties have no recorded complete local evaluation; other validation methods need explicit evidence and review.")
    if summary.get('unreproduced_findings'):gaps.append(f"{summary['unreproduced_findings']} finding candidates have no paired positive reproduction and negative-control record.")
    return gaps

def compact_summary(summary):
    """Persist a bounded progress record, keeping the complete ledger retrievable."""
    result={k:v for k,v in summary.items() if k!='rows'}
    result['gaps']=completion_gaps(summary)
    result['highlights']=[{'id':r['id'],'kind':r['kind'],'title':r['title'],'source_spans':r.get('source_spans',[])[:3],'observation':r.get('observation'),'authority':r['authority']} for r in sorted(summary['rows'],key=lambda r:(r['kind']=='trace_check',bool(r.get('source_spans')),r['kind']=='property'),reverse=True)[:12]]
    return result


def parent_fragments(store,parents,query,limit=8):
    """Round-robin distinct fragments from each selected eligible parent.

    Keep rare records and provenance; no global retrieval across blind workers.
    """
    lanes=[(p.id,fragments(store,p.evidence,query,limit=3)) for p in parents]
    selected=[];seen=set()
    for turn in range(3):
        for parent,items in lanes:
            if turn>=len(items):continue
            item=items[turn]
            if item['fingerprint'] in seen:continue
            seen.add(item['fingerprint']);selected.append(item|{'parent':parent})
            if len(selected)>=limit:return selected
    return selected
