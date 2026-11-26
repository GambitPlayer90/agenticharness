"""Durable claim identities, inheritance eligibility and evidence-aware memory.

Identity is deterministic and deliberately conservative: lexical similarity is not
logical equivalence. Model assertions never become verified facts by themselves.
"""
from __future__ import annotations
import hashlib
import re
from .schema import Hypothesis

NEGATION = frozenset(('not','no','never','cannot','without','neither','nor','unsafe','false','impossible','fails','failed'))

def claim_key(text):
    return ' '.join(re.findall(r'[\w]+|[<>=!]+', text.casefold()))

def claim_id(text):
    return 'H-'+hashlib.sha256(claim_key(text).encode()).hexdigest()[:20]

def merge_hypotheses(existing,updates,allowed):
    ledger={claim_id(h.claim):h.model_copy(deep=True) for h in existing}
    for h in updates:
        h=h.model_copy(deep=True); h.id=claim_id(h.claim)
        h.evidence=list(dict.fromkeys(x for x in h.evidence if x in allowed))[:32]
        h.counterevidence=list(dict.fromkeys(x for x in h.counterevidence if x in allowed))[:32]
        old=ledger.get(h.id)
        if old:
            h.evidence=list(dict.fromkeys(old.evidence+h.evidence))[-32:]
            h.counterevidence=list(dict.fromkeys(old.counterevidence+h.counterevidence))[-32:]
            # A claim with evidence on both sides is unresolved unless a verifier adjudicates it.
            if old.status!=h.status and h.evidence and h.counterevidence: h.status='open'
        if h.status=='supported' and not h.evidence or h.status=='refuted' and not h.counterevidence: h.status='open'
        ledger[h.id]=h
    for key,h in ledger.items(): h.id=key
    return list(ledger.values())

def disposition(c,r):
    if c.status=='failed':return 'invalid'
    if r and (r.integrity_status=='fail' or r.replay_status=='fail' or r.applicability_status=='fail'):return 'invalid'
    if r and r.oracle_status=='fail':return 'refuted'
    if r and (r.disputed or any(a.get('verdict')=='contradicted' for a in r.claim_assessments)):return 'disputed'
    if r and r.oracle_pass:return 'supported'
    if c.status=='partial':return 'partial'
    return 'unresolved'

def eligible(c,r):return disposition(c,r) not in ('invalid','refuted')

def inheritance_record(c,parents):
    prior={claim_id(h.claim) for p in parents for h in p.hypotheses}
    now={claim_id(h.claim) for h in c.hypotheses}
    return {'parents':[p.id for p in parents],'retained':sorted(prior&now),'new':sorted(now-prior),'not_reaffirmed':sorted(prior-now),'counterevidence':sorted({x for h in c.hypotheses for x in h.counterevidence})}

def memory_index(candidates,reviews):
    """Persist four distinct discovery classes; supported means independently
    reviewed, never mathematically proved. Keep opposing observations separately."""
    buckets={k:{} for k in ('review_supported','novel','contradictions','negative')}
    for c in candidates:
        r=reviews.get(c.id); state=disposition(c,r)
        if state=='invalid':continue
        assessments={}
        if r and r.integrity_status=='pass' and r.applicability_status=='pass':
            for a in r.claim_assessments:
                refs=set(a.get('evidence',[]))-set(r.historical_evidence)
                if refs:
                    item=assessments.setdefault(a.get('claim'),{'votes':set(),'refs':set()})
                    item['votes'].add(a.get('verdict'));item['refs'].update(refs)
        for h in c.hypotheses:
            assessed=assessments.get(h.claim,{'votes':set(),'refs':set()});votes=assessed['votes']
            kind='negative' if state=='refuted' or votes=={'contradicted'} else 'contradictions' if 'contradicted' in votes or (h.evidence and h.counterevidence) else 'review_supported' if votes=={'supported'} and eligible(c,r) else 'novel'
            identity=claim_id(h.claim); key=(identity,c.changes or '')
            entry=buckets[kind].setdefault(key,{'id':identity,'claim':h.claim,'patch':c.changes,'candidates':[],'evidence':[],'counterevidence':[]})
            if c.id not in entry['candidates']:entry['candidates'].append(c.id)
            refs=assessed['refs'] if kind=='review_supported' else set(h.evidence)
            entry['evidence']=sorted(set(entry['evidence'])|refs);entry['counterevidence']=sorted(set(entry['counterevidence']+h.counterevidence))
    return {k:list(v.values()) for k,v in buckets.items()}

def retrieve_archive(archive,parents,focus,rng,limit=2):
    from .population import similarity
    pids={p.id for p in parents}; pool=[c for c in archive if c.id not in pids]
    text=focus or ' '.join(h.claim for p in parents for h in p.hypotheses)
    # Relevance, diversity and seeded tie-breaking, without global consensus injection.
    rng.shuffle(pool)
    return sorted(pool,key=lambda c:max((similarity(h.claim,text) for h in c.hypotheses),default=0),reverse=True)[:limit]

def result_discoveries(candidates,reviews,store,*,session_candidates=None):
    """Return reviewed claims from all valid trajectories, preserving disputes.
    Review support is explicitly not proof. Do not merge incompatible patches."""
    memory=memory_index(candidates,reviews)
    key=lambda x:(x['id'],x.get('patch'))
    disputed={key(x) for x in memory['contradictions']+memory['negative']}
    result={}
    by_id={c.id:c for c in candidates}
    for kind in ('review_supported','novel','contradictions'):
        for entry in memory[kind]:
            sources=[by_id[x] for x in entry['candidates'] if x in by_id and eligible(by_id[x],reviews.get(x))]
            if not sources:continue
            identity=key(entry)
            supported=kind=='review_supported' and identity not in disputed
            if identity in result:
                old=result[identity];old['candidates']=sorted(set(old['candidates'])|{c.id for c in sources})
                # Keep reviewed evidence separate from unreviewed citations.
                if old['status']!='review_supported':old['evidence']=sorted(set(old['evidence']+entry['evidence']))
                old['counterevidence']=sorted(set(old['counterevidence']+entry['counterevidence']))
                continue
            result[identity]={**entry,'status':'review_supported' if supported else 'unresolved','patches':sorted({c.changes for c in sources if c.changes}),'candidates':[c.id for c in sources]}
    # The V13 security ledger is the canonical source for controlled/replayed
    # findings. It is merged here so the final Result, exports, TUI and withheld
    # grader all consume the same host-derived state.
    try:
        from .security.ledger import hypotheses as security_hypotheses,ancestors,finding_bundle
        session=list(session_candidates or candidates);session_by_id={c.id:c for c in session}
        for row in security_hypotheses(store):
            if row.status not in ('controlled','replayed','reportable'):continue
            selected=row.gates.get('selected_bundle') or {}
            evidence_ids=list(selected.get('evidence_ids') or sorted({str(x.get('command')) for x in row.observations if x.get('command')}))
            record_workers=set(selected.get('record_workers') or ())
            complete=[]
            for candidate in session:
                lineage={candidate.id,*ancestors(store,candidate.id)}
                if not record_workers<=lineage or not set(evidence_ids)<=set(candidate.evidence):continue
                if eligible(candidate,reviews.get(candidate.id)):complete.append(candidate)
            review_worker=selected.get('review_worker')
            complete.sort(key=lambda c:(c.id==review_worker,c.generation,c.id),reverse=True)
            if not complete:continue
            reporting=complete[0]
            portable=finding_bundle(store,row.id,selected.get('bundle_digest','')) if row.status=='reportable' else None
            if row.status=='reportable' and portable is None:continue
            entry={'id':row.id,'claim':row.property,'patch':reporting.changes,'patches':[reporting.changes] if reporting.changes else [],
                'candidates':[reporting.id],'evidence':evidence_ids,'counterevidence':[],
                'status':row.status,'security_gates':row.gates,'authority':row.authority,
                'hypothesis_worker':row.worker,'support_workers':selected.get('support_workers',[]),
                'reporting_candidate':reporting.id,'review_worker':review_worker,
                'finding_bundle':portable.get('id') if portable else None}
            result[(row.id,reporting.changes)]=entry
    except (ImportError,ValueError,KeyError,TypeError,AttributeError):
        # General and unmigrated read-only sessions retain the existing path.
        pass
    return list(result.values())
