from __future__ import annotations
import random
import re
from .schema import Candidate, Review
from .evolution import eligible, claim_id, NEGATION

def words(text): return set(re.findall(r"[a-zA-Z0-9_]+",text.lower()))
def signature(c:Candidate):
    return words(" ".join(h.claim for h in c.hypotheses)+" "+c.answer[:4000])
def distance(a,b):
    x,y=signature(a),signature(b); return 1-len(x&y)/max(1,len(x|y))

def select_parents(population:list[Candidate],k:int,rng:random.Random,diversity:bool,anchor=None):
    pool=list(population); k=min(k,len(pool))
    if not k: return []
    if anchor is not None and any(c.id==anchor for c in pool):
        first=next(c for c in pool if c.id==anchor); pool.remove(first); chosen=[first]
    else: chosen=[]
    if not diversity: return chosen+rng.sample(pool,k-len(chosen))
    if not chosen: chosen=[pool.pop(rng.randrange(len(pool)))]
    while len(chosen)<k:
        # Weighted stochastic novelty. All candidates have nonzero selection probability.
        weights=[.1+min(distance(p,c) for c in chosen) for p in pool]
        chosen.append(pool.pop(rng.choices(range(len(pool)),weights=weights,k=1)[0]))
    return chosen

def rank(c:Candidate,review:Review|None):
    # Unknown is not failure, and merely checking integrity does not earn points.
    failed=not eligible(c,review)
    oracle=1 if review and review.oracle_pass else -1 if review and review.oracle_status=='fail' else 0
    supported={a.get("claim") for a in review.claim_assessments if a.get("verdict")=="supported" and a.get("evidence")} if review and review.integrity_status=="pass" and review.applicability_status=="pass" else set()
    status={"complete":2,"partial":1,"failed":0}[c.status]
    return (not failed,oracle,bool(c.answer),min(len(supported),5),status)

def archive_update(existing:list[Candidate],new:list[Candidate],reviews:dict[str,Review],limit=64):
    # Keep all candidates in SQLite; archive is a bounded injection index only.
    pool={c.id:c for c in existing+new if eligible(c,reviews.get(c.id))}; chosen=[]; covered=set()
    ranked=sorted(pool.values(),key=lambda c:(rank(c,reviews.get(c.id)),c.id),reverse=True)
    for c in ranked:
        sigs={" ".join(sorted(words(h.claim))) for h in c.hypotheses if h.status!="refuted"}
        if not chosen or sigs-covered:
            chosen.append(c); covered.update(sigs)
        if len(chosen)>=limit: break
    for c in ranked:
        if len(chosen)>=limit: break
        if c not in chosen: chosen.append(c)
    return chosen

def signals(candidates,store):
    # Semantic novelty is approximate; raw evidence hashes avoid counting repeated reads.
    result=set()
    for c in candidates:
        if c.status=="failed": continue
        for h in c.hypotheses:
            result.add("hyp:"+" ".join(sorted(words(h.claim)))+":"+h.status)
        for id in c.evidence:
            e=store.evidence(id)
            if e.kind in ("source","command","search"): result.add("ev:"+e.artifact)
    return result

def adapt(cfg,width,gen,stale,new_signals,unresolved,oracle_pass):
    if gen>=cfg.generations: return width,"generation_limit"
    if not cfg.adaptive: return width,None
    if gen>=cfg.min_generations and oracle_pass: return width,"decisive_oracle"
    if gen>=cfg.min_generations and stale>=cfg.stagnation: return width,"stagnation"
    if unresolved and new_signals: return min(cfg.max_population,width+max(1,width//4)),None
    if not new_signals: return max(cfg.population,cfg.parents,cfg.blind+1,width-1),None
    return width,None


_STOPWORDS=set("a an the is are was were be been being to of and or in on at with for by from that this it as can could may might would should has have had does do did".split())
_ALIASES={"incorrect":"wrong","invalid":"wrong","erroneous":"wrong","failure":"fail","fails":"fail","failed":"fail","reverts":"revert","reverted":"revert","balances":"balance","rounding":"round","rounded":"round","rounds":"round","withdrawals":"withdraw","withdrawal":"withdraw","withdrawing":"withdraw","deposits":"deposit","depositing":"deposit"}
def concepts(text):
    return {_ALIASES.get(w,w) for w in words(text) if w not in _STOPWORDS}
def similarity(a,b):
    x,y=concepts(a),concepts(b)
    if bool(words(a)&NEGATION)!=bool(words(b)&NEGATION):return 0.0
    return len(x&y)/max(1,len(x|y))

def progress(candidates,reviews,store,prior,threshold=.70):
    """Only independent assessments resolve a claim. Novel claims and linked
    observations carry bounded exploratory weight, never verification credit.
    A changed answer is a separate weak exploration signal, not a quality proof.
    """
    from .store import digest
    clusters=[dict(x) for x in prior]; score=0.; novel=0; resolved=0; targets=[]; exploration=0.
    answer_key='__answer_frontier__'
    answer_cluster=next((x for x in clusters if x.get('claim')==answer_key),None)
    if answer_cluster is None:
        answer_cluster={'claim':answer_key,'states':[],'evidence':[],'answers':[]};clusters.append(answer_cluster)
    answers=list(answer_cluster.get('answers',[])); answer_changed=False
    for c in candidates:
        review=reviews.get(c.id)
        if not eligible(c,review):continue
        if c.answer and not c.hypotheses and not any(similarity(c.answer,x)>=threshold for x in answers):
            answers.append(c.answer); answer_changed=True
        # Exact new answer text matters for mathematical alternatives even if
        # their lexical vocabulary is identical (e.g. 41 versus 42).
        if c.answer and not c.hypotheses:
            sha=digest(c.answer.strip().encode()); old=answer_cluster.get('evidence',[])
            if sha not in old:answer_cluster['evidence']=[*old,sha];answer_changed=True
        for h in c.hypotheses:
            matching=[(similarity(h.claim,x['claim']),i) for i,x in enumerate(clusters) if x['claim']!=answer_key]
            idx=max(matching,default=(0,-1))
            if idx[0]<threshold:
                cluster={'claim':h.claim,'states':[],'evidence':[],'assessments':[]};clusters.append(cluster);novel+=1;exploration+=.25
            else:cluster=clusters[idx[1]]
            before=set(cluster['evidence']); refs=set()
            for eid in h.evidence+h.counterevidence:
                try:e=store.evidence(eid)
                except KeyError:continue
                if review and eid in review.historical_evidence:continue
                if e.kind in ('source','command','search','domain_tool','listing'):refs.add(e.kind+':'+e.artifact)
            new=refs-before;cluster['evidence']=sorted(before|refs)
            if new:exploration+=min(.5,.125*len(new))
            assessments=[]
            if review and review.integrity_status=="pass" and review.applicability_status=="pass":
                for a in review.claim_assessments:
                    if a.get('claim')!=h.claim or a.get('verdict') not in ('supported','contradicted'):continue
                    hashes=[]
                    for eid in a.get('evidence',[]):
                        if eid in review.historical_evidence:continue
                        try:ev=store.evidence(eid)
                        except KeyError:continue
                        if ev.kind in ('source','command','search','domain_tool','listing'):hashes.append(ev.artifact)
                    if hashes:assessments.append((a['verdict'],sorted(set(hashes))))
            old={tuple(x) for x in cluster.get('assessments',[])}
            # Credit each distinct independently reviewed observation once;
            # flipping a verdict over the same evidence does not create progress.
            seen_hashes={x[1] for x in old}; observed={ (v,sha) for v,hashes in assessments for sha in hashes }
            fresh={x[1] for x in observed}-seen_hashes
            states={v for v,_ in old|observed}
            if fresh and len(states)==1:score+=1.;resolved+=1
            cluster['assessments']=[list(x) for x in sorted(old|observed)]
            cluster['states']=sorted(states)
            if not states or len(states)>1 or h.questions or h.assumptions or (review and review.disputed):
                targets.append((1+bool(refs)+bool(review and review.disputed)+bool(h.questions),c.id,h.claim))
        for q in c.open_questions[:4]:targets.append((1,c.id,q))
    answer_cluster['answers']=answers[-32:]
    if answer_changed:exploration+=.25
    targets.sort(key=lambda x:(-x[0],x[1],x[2])); distinct=[]
    for weight,cid,claim in targets:
        if not any(similarity(claim,x['claim'])>=threshold for x in distinct):distinct.append({'weight':weight,'candidate':cid,'claim':claim})
    return {'clusters':clusters,'score':score+min(1.,exploration),'confirmed_score':score,'exploration_score':min(1.,exploration),'answer_changed':answer_changed,'novel':novel,'resolved':resolved,'targets':distinct[:32]}

def allocate(cfg,width,gen,stale,progress_score,spent,unresolved,oracle,headroom,estimated_worker_calls,estimated_worker_tokens=0,estimated_worker_dollars=0):
    efficiency=progress_score*10000/max(1,spent)
    if gen>=cfg.generations: return width,'generation_limit',efficiency
    if not cfg.adaptive: return width,None,efficiency
    if gen>=cfg.min_generations and oracle: return width,'decisive_oracle',efficiency
    if gen>=cfg.min_generations and stale>=cfg.stagnation: return width,'stagnation',efficiency
    if not headroom['calls'] or not headroom['tokens'] or not headroom['seconds']: return width,'budget_exhausted',efficiency
    floor=max(cfg.parents,cfg.blind+1,1)
    affordable=int(headroom['calls']/max(1,estimated_worker_calls))
    if estimated_worker_tokens: affordable=min(affordable,int(headroom['tokens']/estimated_worker_tokens))
    if estimated_worker_dollars and headroom['dollars'] is not None: affordable=min(affordable,int(headroom['dollars']/estimated_worker_dollars))
    if affordable<1: return width,'budget_exhausted',efficiency
    target=width
    if unresolved and progress_score and efficiency>=cfg.min_progress_per_10k_tokens: target=min(cfg.max_population,width+max(1,width//4))
    elif not progress_score or efficiency<cfg.min_progress_per_10k_tokens: target=max(floor,width-1)
    if affordable<floor: return width,'budget_exhausted',efficiency
    return min(target,affordable),None,efficiency
