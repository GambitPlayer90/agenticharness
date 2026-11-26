"""Assigned-budget comparisons, with paired seeds and task-cluster resampling.

This complements V8's descriptive post-treatment token matching. Runs with
errors remain visible in completion comparisons; missing grades are not
imputed as clean results. No synthetic or demo rows establish effectiveness.
"""
from __future__ import annotations
from collections import Counter, defaultdict
from math import isfinite
from random import Random
from statistics import mean


def _cluster_summary(pairs, seed, resamples):
    groups=defaultdict(list)
    for task,delta in pairs:
        groups[task].append(delta)
    values=[mean(groups[k]) for k in sorted(groups)]
    if not values:
        return {'pairs':0,'tasks':0,'mean_delta':None,'bootstrap_95':None}
    result={'pairs':len(pairs),'tasks':len(values),'mean_delta':mean(values),'bootstrap_95':None}
    # Repeated seeds on one task are not independent protocols. Resample
    # task means, weighting each task equally. Small samples are descriptive.
    if len(values)>=10:
        rng=Random(seed);n=len(values)
        draws=sorted(mean(rng.choices(values,k=n)) for _ in range(resamples))
        result['bootstrap_95']=[draws[int(.025*(resamples-1))],draws[int(.975*(resamples-1))]]
    return result


def analyze(rows, reference='contextual_v81', *, seed=2026, resamples=2000):
    if not 100<=resamples<=10000:raise ValueError('bootstrap resamples must be in [100,10000]')
    if len(rows)>100000:raise ValueError('benchmark row limit exceeded')
    by_mode=defaultdict(dict)
    for r in rows:
        tier=float(r['scale'])
        if not isfinite(tier) or tier<=0:raise ValueError('invalid budget tier')
        k=(str(r['task']),tier,int(r['repeat']),int(r['seed']))
        if k in by_mode[r['mode']]:raise ValueError('duplicate benchmark run key')
        by_mode[r['mode']][k]=r
    base=by_mode.get(reference,{})
    report={}
    for mode,other in sorted(by_mode.items()):
        if mode==reference:continue
        tiers={}
        for tier in sorted({k[1] for k in set(base)|set(other)}):
            exclusions=Counter(); metrics=defaultdict(list);n=0;clean=0;unresolved=0; grades=0
            for k in sorted(set(base)|set(other)):
                if k[1]!=tier:continue
                a,b=base.get(k),other.get(k)
                if a is None or b is None:exclusions['missing_pair']+=1;continue
                if any(r.get('config',{}).get('offline') or r.get('config',{}).get('provider',{}).get('kind') in (None,'demo') for r in (a,b)):
                    exclusions['fixture_or_unknown_provider']+=1;continue
                if not a.get('environment_id') or a['environment_id']!=b.get('environment_id'):
                    exclusions['environment_mismatch']+=1;continue
                if a.get('config',{}).get('budget')!=b.get('config',{}).get('budget'):
                    exclusions['assigned_budget_mismatch']+=1;continue
                n+=1
                def completed(r):return r.get('stop')!='error' and r.get('selected') is not None and not r.get('grade',{}).get('error')
                ca,cb=completed(a),completed(b)
                metrics['completion'].append((k[0],int(ca)-int(cb)))
                if not ca or not cb:exclusions['incomplete_pair']+=1;continue
                ga,gb=a.get('grade',{}).get('security'),b.get('grade',{}).get('security')
                if not ga or not gb:exclusions['missing_security_grade']+=1;continue
                if ga['root_causes_expected']!=gb['root_causes_expected']:
                    exclusions['grader_mismatch']+=1;continue
                grades+=1;clean+=ga['root_causes_expected']==0
                unresolved+=ga['unresolved_claims']+gb['unresolved_claims']
                for field in ('root_causes_found','rejected_claims','unresolved_claims','reported_claims'):
                    metrics[field].append((k[0],ga[field]-gb[field]))
                if ga['root_causes_expected']:
                    metrics['root_cause_recall'].append((k[0],(ga['root_causes_found']-gb['root_causes_found'])/ga['root_causes_expected']))
                if all(r.get('estimated_calls')==0 and r.get('tokens',0)>0 for r in (a,b)):
                    metrics['reported_tokens'].append((k[0],a['tokens']-b['tokens']))
                else:exclusions['unreported_usage_for_token_metric']+=1
            tiers[str(tier)]={'assigned_pairs':n,'graded_pairs':grades,'clean_control_pairs':clean,'unresolved_claims_combined':unresolved,'excluded':dict(exclusions),'deltas_reference_minus_comparator':{key:_cluster_summary(values,seed,resamples) for key,values in sorted(metrics.items())}}
        report[mode]=tiers
    return {'reference':reference,'seed':seed,'bootstrap_resamples':resamples,'comparisons':report,
            'method':'Pair task, assigned budget tier, repeat and seed; require matching environment and assigned budget. Task means weighted equally; percentile cluster bootstrap across tasks, conditional on observed matched data. Completion includes eligible failed runs; grade metrics are complete-case. No interval below ten distinct tasks. Positive deltas mean more of the named metric, not always better. No multiple-comparison correction or causal guarantee; related tasks and hidden model compute can invalidate interpretations.'}
