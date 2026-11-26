"""Pre-interpretation checks for real security benchmark evidence.

Passing these gates does not establish effectiveness or statistical validity. It
only prevents fixture-heavy, incomplete, or single-task tables from being
mistaken for empirical evidence.
"""
from __future__ import annotations

from collections import Counter


def assess(rows, *, minimum_task_clusters=10):
    real=[];reasons=Counter()
    for row in rows:
        provider=row.get('config',{}).get('provider',{})
        if row.get('config',{}).get('offline') or provider.get('kind') in (None,'demo'):
            reasons['fixture_or_unknown_provider']+=1;continue
        if not row.get('environment_id'):
            reasons['missing_environment_identity']+=1;continue
        real.append(row)
    tasks={str(r.get('task')) for r in real};modes={str(r.get('mode')) for r in real}
    complete=[r for r in real if r.get('stop')!='error' and r.get('selected') is not None and not r.get('grade',{}).get('error')]
    security=[r for r in complete if isinstance(r.get('grade',{}).get('security'),dict)]
    clean=[r for r in security if r['grade']['security'].get('root_causes_expected')==0]
    unresolved=sum(r['grade']['security'].get('unresolved_claims',0) for r in security)
    reported=sum(r.get('grade',{}).get('security',{}).get('reported_claims',0) for r in security)
    gates={
        'real_provider_rows':bool(real),
        'task_clusters':len(tasks)>=minimum_task_clusters,
        'comparators':len(modes)>=2,
        'completion_rate':bool(real) and len(complete)/len(real)>=.8,
        'security_grades':bool(complete) and len(security)==len(complete),
        'clean_controls_present':bool(clean),
        'usage_reported':bool(real) and all(r.get('estimated_calls')==0 and r.get('tokens',0)>0 for r in real),
        'unresolved_disclosed':all('unresolved_claims' in r['grade']['security'] for r in security),
    }
    return {
        'status':'ready_for_cautious_interpretation' if all(gates.values()) else 'insufficient_empirical_evidence',
        'gates':gates,'minimum_task_clusters':minimum_task_clusters,'real_rows':len(real),
        'task_clusters':len(tasks),'modes':sorted(modes),'complete_rows':len(complete),
        'security_graded_rows':len(security),'clean_control_rows':len(clean),
        'reported_claims':reported,'unresolved_claims':unresolved,'excluded':dict(reasons),
        'limitation':'A readiness gate is not a performance score, power calculation, causal guarantee, contamination check or independent replication.'
    }

