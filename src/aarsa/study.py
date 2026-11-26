"""Reproducible, explicitly scoped, read-only study workflow.

Preflight and snapshot validation share one implementation. Human-designated
specifications are version-pinned; source observations measure physical coverage
only. No external commands, network tools, edits or automated approvals.
"""
from __future__ import annotations
from collections import defaultdict
from pathlib import Path
import json
from .study_schema import StudyPlan, relative_path
from .store import digest, dumps
from .coverage import SOURCE_SUFFIXES, merge_intervals

MAX_PLAN_BYTES = 512_000


def load_plan(path: Path) -> StudyPlan:
    with path.expanduser().open('rb') as f:
        raw = f.read(MAX_PLAN_BYTES + 1)
    if len(raw) > MAX_PLAN_BYTES:
        raise ValueError('study plan exceeds size limit')
    return StudyPlan.model_validate_json(raw)


def attach_plan(cfg, plan: StudyPlan):
    """Explicitly enter conservative study mode without raising budgets."""
    from .config import Config
    data = cfg.model_dump()
    data.update(study=plan.model_dump(mode='json'), cartridge='security')
    data['security'].update(review_scope=list(plan.scope), full_review=True)
    data['tools'].update(execution='disabled', allowed_commands=[], allow_edits=False,
                         web_enabled=False, web_fetch_enabled=False,
                         web_search_provider='disabled', mcp_servers={})
    # No opaque external executable provider in read-only study mode.
    # Existing oracle commands cannot be exercised under these permissions.
    data['verify'].update(checks=[], decisive_oracle=False)
    data['policy']['transfer_dataset']=None
    data['text_baseline']='none'
    return Config.model_validate(data)


def selected_paths(plan, manifest):
    source = {p for p in manifest if p.endswith(SOURCE_SUFFIXES)}
    paths = set()
    for s in map(relative_path, plan.scope):
        found = {p for p in source if s == '.' or p == s or p.startswith(s.rstrip('/') + '/')}
        if not found:
            raise ValueError(f'study scope has no pinned source match: {s}')
        paths.update(found)
    return paths


def validate_snapshot(plan: StudyPlan, manifest: dict, read):
    """Validate exact source/document references against one immutable snapshot."""
    scope = selected_paths(plan, manifest)
    pinned_sources = {relative_path(p.path): p.sha256 for p in plan.source_inventory}
    if set(pinned_sources) != scope:
        raise ValueError('source inventory does not match scoped paths (source added, removed, or not sealed)')
    for path, sha in pinned_sources.items():
        if manifest[path]['sha'] != sha:
            raise ValueError('scoped source changed since plan sealing: '+path)
    documents = {}
    for doc in plan.documents:
        path = relative_path(doc.path)
        if path not in manifest or manifest[path]['sha'] != doc.sha256:
            raise ValueError(f'document missing or changed since plan approval: {path}')
        documents[path] = doc.role
    cache = {}
    def anchor(a, allowed):
        path = relative_path(a.path)
        if path not in allowed:
            raise ValueError(f'anchor outside designated files: {path}')
        if manifest[path]['sha'] != a.sha256:
            raise ValueError(f'anchor file changed since plan approval: {path}')
        if path not in cache:
            raw = read(path)
            if digest(raw) != manifest[path]['sha']:
                raise ValueError(f'snapshot integrity mismatch: {path}')
            try:
                cache[path] = raw.decode('utf-8').splitlines(keepends=True)
            except UnicodeDecodeError as e:
                raise ValueError(f'anchor requires UTF-8 text: {path}') from e
        lines = cache[path]
        if a.end > len(lines):
            raise ValueError(f'anchor outside file: {path}:{a.start}-{a.end}')
        excerpt = ''.join(lines[a.start-1:a.end]).encode()
        if not excerpt.strip():
            raise ValueError(f'blank anchor: {path}:{a.start}-{a.end}')
        return {'path': path, 'start': a.start, 'end': a.end, 'sha': manifest[path]['sha'],
                'excerpt_sha': digest(excerpt)}
    obligations = []
    for o in plan.obligations:
        obligations.append({'id': o.id, 'statement': o.statement, 'category': o.category,
                            'conditions': o.conditions, 'control': o.control,
                            'specification': [anchor(a, documents) for a in o.specification],
                            'implementation': [anchor(a, scope) for a in o.implementation]})
    return {'schema_version': 1, 'plan_id': digest(dumps(plan.model_dump(mode='json')).encode()),
            'baseline': digest(dumps(manifest).encode()), 'title': plan.title,
            'research_question': plan.research_question, 'scope': sorted(scope),
            'documents': [{'path': p, 'role': r, 'sha': manifest[p]['sha']} for p,r in sorted(documents.items())],
            'obligations': obligations,
            'note': 'Human-designated study intent and source anchors, not an authoritative proof of intended behavior.'}


def preflight(root, home, cfg):
    from .workspace import check_project, project_config, scan
    import stat
    if cfg.study is None:
        raise ValueError('load a study plan first')
    root = check_project(Path(root)); cfg = project_config(cfg, root, home)
    files = scan(root, cfg.tools)
    manifest = {p: {'sha': digest(raw), 'mode': stat.S_IMODE((root/p).stat().st_mode)&0o777} for p,raw in files.items()}
    result = validate_snapshot(cfg.study, manifest, files.__getitem__)
    result['workspace_files'] = len(manifest)
    result['workspace_bytes'] = sum(map(len, files.values()))
    result['provider'] = {'kind': cfg.provider.kind, 'model': cfg.provider.model, 'offline': cfg.offline}
    result['budget'] = cfg.budget.model_dump()
    result['policy'] = cfg.policy.kind
    return result


def pin(store, cfg):
    if cfg.study is None:
        return
    manifest = store.meta('baseline')
    pinned = validate_snapshot(cfg.study, manifest, lambda p: store.get(manifest[p]['sha']))
    store.set_meta('study/pinned', pinned)
    store.event('study.pinned', plan_id=pinned['plan_id'], baseline=pinned['baseline'], obligations=len(pinned['obligations']))


def report(store):
    from .property_lab import _source
    pinned = store.meta('study/pinned')
    if not pinned:
        return {'status': 'no_study', 'note': 'This session has no pinned study plan.'}
    manifest = store.meta('baseline', {})
    if digest(dumps(manifest).encode()) != pinned['baseline']:
        raise ValueError('study baseline mismatch')
    # Validate observations, do not count candidate assertions as document reads.
    spans = defaultdict(list)
    candidate_ids = {i for c in store.candidates() for i in c.evidence}
    for ident in sorted(candidate_ids):
        s = _source(store, manifest, ident)
        if s and not store.evidence(ident).meta.get("project_history"):
            spans[s['path']].append((s['start'], s['end']))
    unions = {p:merge_intervals(s) for p,s in spans.items()}
    def coverage(a):
        n = sum(max(0, min(y,a['end'])-max(x,a['start'])+1) for x,y in unions.get(a['path'], []))
        return {**a, 'observed_lines': n, 'total_lines': a['end']-a['start']+1,
                'fully_observed': n == a['end']-a['start']+1}
    rows = []
    assessments = store.meta('study/assessments', [])
    for o in pinned['obligations']:
        docs = [coverage(a) for a in o['specification']]
        code = [coverage(a) for a in o['implementation']]
        rows.append({**o, 'specification': docs, 'implementation': code,
                     'all_anchors_observed': all(a['fully_observed'] for a in docs+code),
                     'state': 'human_review_required',
                     'assessments': [a for a in assessments if a['obligation'] == o['id']]})
    info = store.info()
    return {'status': info['status'], 'session': info['id'], 'plan_id': pinned['plan_id'],
            'baseline': pinned['baseline'], 'title': pinned['title'], 'scope': pinned['scope'],
            'documents': pinned['documents'], 'obligations': rows,
            'summary': {'obligations': len(rows), 'all_anchors_observed': sum(r['all_anchors_observed'] for r in rows),
                        'human_assessed': sum(bool(r['assessments']) for r in rows), 'assessment_records': len(assessments), 'human_validated': 0}, 'usage': store.usage(),
            'limitations': ['Physical observation is not comprehension, semantic coverage or correctness.',
                            'No automatically validated obligations. Independent controls and human review are required.']}


def brief(value):
    if value.get('status') == 'no_study':
        return value['note']
    lines = [f"Study: {value['title']}", f"Plan: {value['plan_id'][:16]} · baseline: {value['baseline'][:16]}",
             f"{len(value['scope'])} scoped source files · {len(value['documents'])} pinned documents · {len(value['obligations'])} obligations"]
    if 'summary' in value:
        lines.append(f"Anchor coverage: {value['summary']['all_anchors_observed']}/{value['summary']['obligations']} obligations fully observed; {value['summary']['human_assessed']} manually assessed")
        for o in value['obligations'][:100]:
            lines.append(f"  {o['id']} [{'observed' if o['all_anchors_observed'] else 'incomplete'}] {o['statement']}")
            if o["assessments"]:
                lines.append("    Latest manual judgment (unverified): " + o["assessments"][-1]["verdict"])
    else:
        b = value['budget']; lines.append(f"Provider: {value['provider']['kind']} / {value['provider']['model'] or '(not configured)'}")
        lines.append(f"Policy: {value['policy']} · ceilings {b['calls']} calls, {b['tokens']} tokens, {b['seconds']}s · {b['concurrency']} concurrent")
        lines.append('Preflight passed. No model calls or subprocesses executed.')
    return '\n'.join(lines)


def assess(store, obligation, verdict, reason, evidence):
    """Record a user judgment; never a tool or automatic model action.

    This is an audit trail of the user's assertion, not an authenticated identity
    or proof of independent execution. Revisions append; no earlier row erased.
    Caller holds the session lock.
    """
    import time
    from .property_lab import _source
    if store.info()['status'] == 'running':
        raise ValueError('stop the session before assessing an obligation')
    pinned = store.meta('study/pinned')
    if not pinned or obligation not in {o['id'] for o in pinned['obligations']}:
        raise ValueError('unknown pinned study obligation')
    if verdict not in ('consistent','inconsistent','undetermined') or not reason.strip() or len(reason) > 5000:
        raise ValueError('invalid assessment verdict or reason')
    ids = sorted(set(evidence))
    if len(ids) > 32:
        raise ValueError('assessment evidence limit exceeded')
    manifest = store.meta('baseline')
    observed = {i for c in store.candidates() for i in c.evidence}
    for ident in ids:
        if ident not in observed:
            raise ValueError('assessment evidence is not linked to a candidate')
        e = store.evidence(ident)
        store.get(e.artifact)
        if e.kind == 'source' and not _source(store,manifest,ident):
            raise ValueError('assessment source evidence does not match pinned bytes')
    if verdict != 'undetermined' and not ids:
        raise ValueError('determinate assessments require linked evidence')
    with store.transaction():
        rows = store.meta('study/assessments', [])
        if len(rows) >= 4096:
            raise ValueError('assessment history limit exceeded')
        item = {'sequence':len(rows)+1,'obligation':obligation,'verdict':verdict,
                'reason':reason,'evidence':ids,'recorded_at':time.time(),
                'plan_id':pinned['plan_id'],'baseline':pinned['baseline'],
                'source':'user_asserted_not_independently_verified'}
        rows.append(item);store.set_meta('study/assessments',rows)
        store.event('study.assessed',obligation=obligation,sequence=item['sequence'],verdict=verdict)
    return item


def seal_draft(root, home, cfg, draft_path, output):
    """Seal only explicitly human-written plan fields; no model or auto-approval.

    Input can omit SHA-256 or use an empty string. An already supplied hash must
    match; changed content requires explicit human revision of the draft.
    Output is created exclusively to avoid silent replacement of approval files.
    """
    from .workspace import check_project, project_config, scan
    import stat
    root=check_project(Path(root)); cfg=project_config(cfg,root,home)
    with draft_path.open('rb') as f:raw=f.read(MAX_PLAN_BYTES+1)
    if len(raw)>MAX_PLAN_BYTES:raise ValueError('study draft exceeds size limit')
    data=json.loads(raw);files=scan(root,cfg.tools)
    manifest={p:{'sha':digest(b),'mode':stat.S_IMODE((root/p).stat().st_mode)&0o777} for p,b in files.items()}
    def seal(obj):
        name=relative_path(obj['path'])
        if name not in manifest:raise ValueError('missing draft path: '+name)
        sha=manifest[name]['sha']
        if obj.get('sha256') not in ('',None,sha):raise ValueError('existing hash differs; review draft and source: '+name)
        obj['sha256']=sha
    if not data.get('source_inventory'):
        from types import SimpleNamespace
        selected=selected_paths(SimpleNamespace(scope=data['scope']),manifest)
        data['source_inventory']=[{'path':p,'sha256':manifest[p]['sha']} for p in sorted(selected)]
    else:
        for item in data['source_inventory']:seal(item)
    for d in data['documents']:seal(d)
    for o in data['obligations']:
        for a in o['specification']+o['implementation']:seal(a)
    plan=StudyPlan.model_validate(data)
    validate_snapshot(plan,manifest,files.__getitem__)
    with output.open('x',encoding='utf-8') as f:f.write(plan.model_dump_json(indent=2)+'\n')
    return {'path':str(output),'plan_id':digest(dumps(plan.model_dump(mode='json')).encode()),'note':'Hashes sealed, not human-approved or independently validated. Review the saved plan before use.'}
