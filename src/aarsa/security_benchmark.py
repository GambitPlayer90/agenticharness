"""Post-investigation, multi-root-cause benchmark with withheld evaluators.

The evaluator is user-owned code and has no access to the model. It receives
only final reported discoveries grouped by candidate checkout. Adjudications
are never transferred to the active investigation. Repeated root cause IDs
count once, regardless of how many workers describe them.
"""
from __future__ import annotations
from collections import defaultdict
import json
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from .store import digest, dumps
from .workspace import Workspace, scan
from .tools import ToolRunner
from .evolution import eligible


def validate_assessments(payload, expected_claims, root_causes):
    if not isinstance(payload,dict) or set(payload) != {'assessments'} or not isinstance(payload['assessments'],list):
        raise ValueError('grader must emit a JSON object containing assessments')
    seen=set();rows=[]
    for row in payload['assessments']:
        if not isinstance(row,dict) or set(row) - {'claim_id','verdict','root_cause','rationale'}:
            raise ValueError('invalid assessment row')
        ident=row.get('claim_id');verdict=row.get('verdict');root=row.get('root_cause')
        if not isinstance(ident,str) or ident not in expected_claims or ident in seen or verdict not in ('accepted','rejected','unresolved'):
            raise ValueError('invalid, duplicate or unexpected claim ID/verdict')
        if verdict=='accepted' and (not isinstance(root,str) or root not in root_causes):
            raise ValueError('accepted claim requires a withheld known root cause ID')
        if verdict!='accepted' and root is not None:
            raise ValueError('only accepted claims may have a root cause ID')
        rationale=row.get('rationale','')
        if not isinstance(rationale,str) or len(rationale)>4000:raise ValueError('invalid rationale')
        seen.add(ident);rows.append({'claim_id':ident,'verdict':verdict,'root_cause':root,'rationale':rationale})
    if seen!=set(expected_claims):raise ValueError('grader must explicitly assess each submitted claim')
    return rows


def metrics(expected, reported, assessments):
    """Aggregate claim variants without crediting duplicate root causes.

    Missing/contradictory assessments are unresolved, not silent successes.
    Accepted claims with conflicting root-cause assignments remain unresolved.
    Precision is claim-level (duplicate true claims are not false); report a
    separate duplication count and root-cause recall.
    """
    by_claim=defaultdict(list)
    for row in assessments:
        by_claim[row['claim_id']].append(row)
    accepted=[];rejected=[];unresolved=[];roots=set()
    for claim in sorted(reported):
        rows=by_claim[claim]; positives={r['root_cause'] for r in rows if r['verdict']=='accepted'}
        # A valid independent variant is enough; contradictory root IDs require
        # review. All variants must have completed before rejecting a claim.
        if len(positives)==1:
            roots.update(positives);accepted.append(claim)
        elif not positives and rows and all(r['verdict']=='rejected' for r in rows):
            rejected.append(claim)
        else:unresolved.append(claim)
    n=len(reported);graded=len(accepted)+len(rejected)
    return {'root_causes_expected':len(expected),'root_causes_found':len(roots),'root_causes':sorted(roots),
            'missed_root_causes':sorted(set(expected)-roots),'root_cause_recall':len(roots)/len(expected) if expected else None,
            'reported_claims':n,'accepted_claims':len(accepted),'rejected_claims':len(rejected),'unresolved_claims':len(unresolved),
            'duplicate_accepted_claims':len(accepted)-len(roots),'adjudicated_precision':len(accepted)/graded if graded else None,
            'precision_lower_bound':len(accepted)/n if n else None,'precision_upper_bound':(len(accepted)+len(unresolved))/n if n else None,
            'claim_dispositions':{'accepted':accepted,'rejected':rejected,'unresolved':unresolved}}


async def grade_security(store, cfg, result, oracle_dir, argv, expected_root_causes, *, max_candidates=64):
    start=time.monotonic();workspace=Workspace(store,cfg.tools)
    expected=set(expected_root_causes)
    if len(expected)!=len(expected_root_causes) or any(not isinstance(x,str) or not x.strip() or len(x)>256 for x in expected):
        raise ValueError('expected_root_causes must be distinct nonempty IDs')
    by_candidate=defaultdict(list); reported=set();reviews={r.candidate:r for r in result.reviews}
    for d in result.discoveries:
        # Claim identity includes patch identity; different execution states
        # are distinct reported variants, not silently merged by text.
        ident='F-'+digest(dumps([d.get('id'),d.get('patch'),d.get('claim')]).encode())[:24]
        reported.add(ident)
        for cid in dict.fromkeys(d.get('candidates',[])):
            try:c=store.candidate(cid)
            except KeyError:continue
            if not eligible(c,reviews.get(cid)):continue
            own_ids=set(c.evidence)
            evidence=[]
            for eid in dict.fromkeys(d.get('evidence',[])+d.get('counterevidence',[])):
                if eid not in own_ids:continue
                try:
                    e=store.evidence(eid)
                    evidence.append({'id':eid,'kind':e.kind,'source':e.source,'artifact':e.artifact,'meta':e.meta})
                except KeyError:continue
            by_candidate[cid].append({'claim_id':ident,'claim':d.get('claim'),'status':d.get('status'),
                'evidence':evidence,'finding_bundle':d.get('finding_bundle')})
    assessments=[];runs=[]
    # Every candidate receives a distinct checkout and grader copy. Missing
    # variants are retained as unresolved, preventing a false rejection.
    for idx,(cid,claims) in enumerate(sorted(by_candidate.items())):
        ids={c['claim_id'] for c in claims}
        if idx>=max_candidates:
            runs.append({'candidate':cid,'error':'grader_candidate_limit'})
            assessments.extend({'claim_id':x,'verdict':'unresolved','root_cause':None} for x in ids);continue
        with tempfile.TemporaryDirectory(prefix='security-grade-',dir=store.path) as tmp:
            root=Path(tmp)/'checkout';grader=Path(tmp)/'oracle';workspace.checkout(root);grader.mkdir()
            c=store.candidate(cid)
            if c.changes:workspace.apply(root,c.changes)
            files=scan(oracle_dir,cfg.tools)
            for name,raw in files.items():
                if name in ('__aarsa_findings.json','__aarsa_answer.txt'):raise ValueError('reserved grader filename')
                p=grader/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(raw);p.chmod((oracle_dir/name).stat().st_mode&0o777)
            # Materialize immutable support harnesses beside the withheld
            # evaluator.  They are inputs for inspection/reproduction and are
            # never applied to the production checkout implicitly.
            try:
                from .security import ledger
                for claim in claims:
                    ident=claim.pop('finding_bundle',None);materialized=[]
                    if not ident:continue
                    bundle=ledger.record(store,ident)
                    if bundle.get('kind')!='finding_bundle':raise ValueError('invalid finding bundle record')
                    for key,item in sorted((bundle.get('harness_artifacts') or {}).items()):
                        rel=Path('__aarsa_bundle')/claim['claim_id']/key
                        if rel.is_absolute() or '..' in rel.parts:raise ValueError('unsafe finding bundle path')
                        raw=store.get(item['sha']);path=grader/rel;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
                        materialized.append({'path':rel.as_posix(),'sha':item['sha'],'source_path':item['path'],'record':item['record']})
                    claim['support_bundle']={'id':ident,'bundle_digest':bundle.get('bundle_digest'),'files':materialized,
                        'record_ids':bundle.get('record_ids',[]),'baseline':bundle.get('baseline')}
            except (ImportError,KeyError,ValueError,TypeError,OSError) as exc:
                raise ValueError('finding bundle materialization failed') from exc
            (grader/'__aarsa_findings.json').write_text(dumps({'candidate':cid,'claims':claims}),encoding='utf-8')
            (grader/'__aarsa_answer.txt').write_text(c.answer,encoding='utf-8')
            before={n:digest(raw) for n,raw in scan(grader,cfg.tools).items()}
            runner=ToolRunner(store,workspace,root,'hidden-security-grader',SimpleNamespace(remaining=lambda:cfg.tools.timeout))
            try:
                e=await runner.run(argv,grader=grader);meta=e['meta'];raw=json.loads(store.get(e['artifact']))
                if meta.get('exit_code')!=0 or meta.get('timed_out') or meta.get('truncated') or before!={n:digest(b) for n,b in scan(grader,cfg.tools).items()}:
                    raise ValueError('grader incomplete or changed its inputs')
                rows=validate_assessments(json.loads(raw['stdout']),ids,expected)
                assessments.extend(r|{'candidate':cid} for r in rows);runs.append({'candidate':cid,'evidence':e['id'],'assessed':len(rows)})
            except Exception as exc:
                assessments.extend({'claim_id':x,'verdict':'unresolved','root_cause':None,'candidate':cid} for x in ids)
                runs.append({'candidate':cid,'error':f'{type(exc).__name__}: {str(exc)[:200]}'})
    summary=metrics(expected,reported,assessments)
    return {'pass':(result.selected is not None or bool(summary['root_causes_found'])) and (not expected or summary['root_cause_recall']==1) and not summary['rejected_claims'] and not summary['unresolved_claims'],
            'security':summary,'assessments':assessments,'grader_runs':runs,'seconds':time.monotonic()-start,
            'limitation':'Withheld root-cause catalogue and trusted grader determine labels; unknown discoveries are unresolved/rejected according to the evaluator. No automatic proof of real-world audit completeness.'}
