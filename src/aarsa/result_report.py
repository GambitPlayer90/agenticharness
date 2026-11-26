"""Deterministic, no-extra-inference result reporting. Never call an unfinished
activity note a final answer. Evidence records distinguish observations from claims."""
from __future__ import annotations


def partial_answer(candidates,reviews,store,stop):
    lines=['Investigation stopped before a complete supported answer was available. Completed observations and open claims are preserved.']
    seen=set();claims=[];observations=[];questions=[];errors=[]
    for c in candidates:
        r=reviews.get(c.id)
        if c.error and c.error not in errors:errors.append(c.error)
        for h in c.hypotheses:
            key=h.claim.casefold().strip()
            if key in seen:continue
            seen.add(key)
            supported=bool(r and any(a.get('claim')==h.claim and a.get('verdict')=='supported' for a in r.claim_assessments))
            label='review-supported, not proof' if supported else 'unresolved / worker-reported'
            refs=[]
            for eid in h.evidence[:4]:
                try:refs.append(store.evidence(eid).source)
                except KeyError:pass
            claims.append(f'- [{label}] {h.claim}'+(' — '+', '.join(refs) if refs else ''))
        for eid in c.evidence:
            try:e=store.evidence(eid)
            except KeyError:continue
            if e.kind in ('source','search','listing','command','web_search','tool_discovery') and (e.kind,e.source) not in seen:
                seen.add((e.kind,e.source));observations.append(f'- {e.kind}: {e.source} ({eid})')
        questions.extend(c.open_questions)
    if claims:lines+=['\n## Candidate findings',*claims[:20]]
    if observations:lines+=['\n## Observations retained',*observations[:16]]
    if questions:lines+=['\n## Remaining questions',*('- '+q for q in list(dict.fromkeys(questions))[:12])]
    if errors:lines+=['\n## Execution limits',*('- '+e for e in errors[:5])]
    if not claims and not observations:lines.append('No substantive evidence was collected; no result is established.')
    return '\n'.join(lines)


def diagnostics(store,cfg,budget,stop,candidates):
    if stop=='budget_exhausted':
        last=store.meta('last_budget_stop',{})
        # Auxiliary role caps do not explain a global scheduling stop.
        if last.get('reason')=='role_limit':last={}
        if not last:
            last={'reason':'generation_affordability','message':'Not enough local compute allowance remained for another viable generation.'}
        msg=last.get('message','Local computation limit reached.')
    else:msg={'generation_limit':'Configured generation count completed.','stagnation':'Stopped after insufficient measured progress.','all_workers_failed':'No worker returned usable work.','decisive_oracle':'A configured protected oracle passed.','primary_complete':'Primary attempt completed without a material unresolved compute request; not an independent proof.','no_distinct_unresolved_frontier':'No distinct unresolved frontier remained; not proof of completeness.','audit_incomplete':'Source/property research remains incomplete; no comprehensive audit is established.'}.get(stop,stop)
    return {'reason':stop,'message':msg,'local_budget':cfg.budget.model_dump(),'remaining':budget.headroom(),'worker_errors':list(dict.fromkeys(c.error for c in candidates if c.error))[:12]}


def report_details(result,store=None):
    from pathlib import Path
    if isinstance(store,(Path,str)):
        from .store import Store
        reader=Store(Path(store),readonly=True)
        try:return report_details(result,reader)
        finally:reader.close()
    """Compact, useful report for the main chat; inspectors are optional."""
    out=[]
    if result.discoveries and "## Cross-population discoveries (review support is not proof)" not in result.answer:
        out.append('## Findings across the population')
        for d in result.discoveries[:24]:
            sources=[]
            if store:
                for eid in d.get('evidence',[])[:4]:
                    try:sources.append(store.evidence(eid).source)
                    except KeyError:pass
            out.append(f"- [{d.get('status','unresolved')}] {d.get('claim','')}"+(' — '+', '.join(sources) if sources else ''))
        if len(result.discoveries)>24:out.append(f'Additional recorded discoveries: {len(result.discoveries)-24}. Full result remains in the session.')
    review=next((r for r in result.reviews if r.candidate==result.selected),None)
    if review:
        out.append(f'## Verification\nIntegrity: {review.integrity_status} · Replay: {review.replay_status} · State applicability: {review.applicability_status} · Oracle: {review.oracle_status}')
        if review.critique.strip():out.append(review.critique[:2500])
        if review.disputed:out.append('Unresolved challenges:\n'+'\n'.join('- '+s for s in review.disputed[:12]))
        if review.experiments:out.append('Suggested further checks:\n'+'\n'.join('- '+s for s in review.experiments[:8]))
    if store and result.selected:
        try:
            c=store.candidate(result.selected)
            if c.open_questions:out.append('## Open questions\n'+'\n'.join('- '+x for x in c.open_questions[:12]))
            sources=[]
            for eid in c.evidence:
                try:e=store.evidence(eid)
                except KeyError:continue
                if e.kind in ('source','command','web_search','search') and e.source not in sources:sources.append(e.source)
            if sources:out.append('## Observed source references\n'+'\n'.join('- '+x for x in sources[:16]))
        except KeyError:pass
    coverage=result.diagnostics.get('audit_coverage')
    if coverage is not None:
        out.append(f"## Source observation coverage\n{coverage['fully_read_files']}/{coverage['source_files']} files fully read · {coverage['observed_lines']}/{coverage['total_lines']} lines observed. Physical observations only, not semantic review.")
        if coverage.get('excluded_source_files'):out.append(f"{coverage['excluded_source_files']} source files outside the selected reporting scope.")
        if coverage.get('unobserved_files'):out.append('Not fully observed (bounded list): '+', '.join(coverage['unobserved_files'][:20]))
    research=result.diagnostics.get('property_progress')
    if research is not None:
        out.append(f"## Property-driven research\n{research['source_linked_properties']} source-linked properties · {research['properties_with_plan']} with experiment plans · {research['properties_with_observation']} with complete local observations ({research['properties_with_trace']} exact trace checks).\n{research['trace_holds']} holding traces · {research['trace_violations']} violating traces. These are observations, not independent proof.")
        out.append(f"Independent review passes represented: {research.get('independent_reviews',0)} candidate(s); passing configured protected oracles: {research.get('protected_oracles_passed',0)}.")
        if research.get('counts'):out.append('Research records: '+', '.join(f'{k}: {v}' for k,v in sorted(research['counts'].items())))
        for row in research.get('highlights',[]):
            label=('trace holds' if row['observation']['holds'] else 'trace violation') if row.get('observation') else 'model-proposed '+row['kind']
            refs=', '.join(f"{x['path']}:{x['start']}-{x['end']}" for x in row.get('source_spans',[]))
            out.append(f"- [{label}] {row['title']}"+(' — '+refs if refs else '')+f" ({row['id']})")
        if research['records']>len(research.get('highlights',[])):out.append(f"{research['records']-len(research.get('highlights',[]))} additional records retained; use /properties to browse exact records.")
        if research.get('gaps'):out.append('Outstanding validation gaps:\n'+'\n'.join('- '+g for g in research['gaps']))
    study=result.diagnostics.get('study')
    if study is not None:
        out.append(f"## Pinned research study\n{study['all_anchors_observed']}/{study['obligations']} obligations fully observed. No automatic semantic validation. Use /study report or aarsa inspect {result.session} study.")
    if result.diagnostics.get('message'):out.append('Stop reason: '+result.diagnostics['message'])
    if result.stop_reason=='budget_exhausted':out.append('Local session allowance reached, not necessarily provider credits. Use /continue to extend the allowance explicitly.')
    if result.limitations:out.append('Limitations:\n'+'\n'.join('- '+x for x in result.limitations))
    return '\n\n'.join(out)
