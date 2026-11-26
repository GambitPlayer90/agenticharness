"""Structural identity and provenance-aware diversity archive.
Similarity is retrieval only, never logical adjudication."""
from __future__ import annotations
import re
from collections import Counter
from .store import digest,dumps

def structural_id(text,*,context=()):
    tokens=re.findall(r'''"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\w+|[^\w\s]''',text)
    return digest(dumps([tokens,list(context)]).encode())

def relation(a,b):return 'structurally_identical' if structural_id(a)==structural_id(b) else 'unknown'

def retrieve(query,rows,limit=8):
    terms=Counter(re.findall(r'\w+|[^\w\s]',query.casefold()))
    def score(row):
        target=Counter(re.findall(r'\w+|[^\w\s]',str(row.get('claim','')).casefold()))
        return sum((terms&target).values())/max(1,sum((terms|target).values()))
    return sorted(rows,key=lambda r:(-score(r),str(r.get('id',''))))[:limit]

def niche_records(store,candidates,reviews):
    from .evolution import eligible
    cells={};evidence_cache={}
    for c in candidates:
        if not eligible(c,reviews.get(c.id)):continue
        components=set();methods=set();evidence=set()
        for ident in c.evidence:
            try:
                if ident not in evidence_cache:evidence_cache[ident]=store.evidence(ident)
                e=evidence_cache[ident]
            except KeyError:continue
            if e.worker!=c.id:continue
            if e.kind=='source':components.add(e.meta.get('path',e.source));methods.add('source');evidence.add(e.artifact)
            elif e.kind=='command':methods.add('execution');evidence.add(e.artifact)
            elif e.kind=='web_document':methods.add('research');evidence.add(e.artifact)
        if not components:components={'unlocalized'}
        if not methods:methods={'reasoning'}
        claims=sorted({structural_id(h.claim,context=sorted(h.assumptions)) for h in c.hypotheses if h.status!='refuted'})
        for path in sorted(components):
            for method in sorted(methods):
                key=dumps([path,method]);cell=cells.setdefault(key,[])
                signature=digest(dumps([claims,sorted(evidence)]).encode())
                if any(x['signature']==signature for x in cell):continue
                cell.append({'candidate':c.id,'signature':signature,'parents':c.parents,'claims':claims,'evidence':sorted(evidence),'verified_oracle':bool(reviews.get(c.id) and reviews[c.id].oracle_pass and reviews[c.id].oracle_protected)})
    return cells
