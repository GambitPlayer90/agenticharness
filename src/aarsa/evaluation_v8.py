"""Descriptive paired comparisons of independent, completed benchmark runs.

These metrics use withheld grader outputs; fixture providers and estimated
inference usage are explicitly excluded from real-model comparisons.
"""
from __future__ import annotations
from collections import Counter
from .store import digest, dumps


def environment_id(cfg, baseline, grader):
    """Fingerprints input/environment identity, not provider determinism."""
    # Compare the same providers, tools, source and withheld grader. Strategy
    # settings intentionally differ; budget tier and seed are separate keys.
    return digest(dumps([baseline, grader, cfg.cartridge, cfg.offline, cfg.provider.model_dump(),
                         [p.model_dump() for p in cfg.worker_providers],
                         cfg.scout_provider.model_dump() if cfg.scout_provider else None,
                         cfg.verifier_provider.model_dump() if cfg.verifier_provider else None,
                         cfg.tools.model_dump(), [p.model_dump() for p in cfg.fallback_providers],
                         cfg.focused_provider.model_dump() if cfg.focused_provider else None,
                         cfg.context.model_dump(), cfg.security.model_dump(),
                         cfg.study.model_dump(mode="json") if cfg.study else None]).encode())


def paired_security(rows, reference='contextual_v8', tolerance=.1):
    """Report exclusions and raw paired outcomes; no synthetic performance scores."""
    if not 0 <= tolerance <= 1:
        raise ValueError('tolerance must be in [0,1]')
    key = lambda r: (r['task'], r['scale'], r['repeat'], r['seed'])
    by_mode = {}
    for row in rows:
        pair = by_mode.setdefault(row['mode'], {})
        k = key(row)
        if k in pair:
            raise ValueError('duplicate benchmark run key')
        pair[k] = row
    anchors = by_mode.get(reference, {})
    comparisons = {}
    for mode, items in sorted(by_mode.items()):
        if mode == reference:
            continue
        reasons = Counter(); matches = []
        for k in sorted(set(anchors)|set(items)):
            a,b = anchors.get(k),items.get(k)
            if not a or not b:
                reasons['missing_pair'] += 1; continue
            if not a.get('environment_id') or a.get('environment_id') != b.get('environment_id'):
                reasons['environment_mismatch'] += 1; continue
            if any(r.get('config',{}).get('offline') or r.get('config',{}).get('provider',{}).get('kind') in (None,'demo') for r in (a,b)):
                reasons['fixture_or_unknown_provider'] += 1; continue
            if any('security' not in r.get('grade',{}) or r.get('stop')=='error' for r in (a,b)):
                reasons['missing_security_grade'] += 1; continue
            if any(r.get('estimated_calls') != 0 or not r.get('tokens',0) > 0 for r in (a,b)):
                reasons['unreported_usage'] += 1; continue
            if abs(a['tokens']-b['tokens'])/max(a['tokens'],b['tokens']) > tolerance:
                reasons['token_mismatch'] += 1; continue
            ga,gb = a['grade']['security'],b['grade']['security']
            if ga['root_causes_expected'] != gb['root_causes_expected']:
                reasons['grader_mismatch'] += 1; continue
            matches.append({'task':k[0],'scale':k[1],'repeat':k[2],'seed':k[3],
                            'reference_tokens':a['tokens'],'baseline_tokens':b['tokens'],
                            'reference_roots':ga['root_causes_found'],'baseline_roots':gb['root_causes_found'],
                            'reference_rejected':ga['rejected_claims'],'baseline_rejected':gb['rejected_claims'],
                            'reference_unresolved':ga['unresolved_claims'],'baseline_unresolved':gb['unresolved_claims']})
        comparisons[mode]={'matched_runs':len(matches),'excluded':dict(reasons),'pairs':matches,
                           'reference_root_total':sum(x['reference_roots'] for x in matches), 'baseline_root_total':sum(x['baseline_roots'] for x in matches),
                           'reference_more_roots':sum(x['reference_roots']>x['baseline_roots'] for x in matches), 'baseline_more_roots':sum(x['reference_roots']<x['baseline_roots'] for x in matches)}
    return {'reference':reference, 'relative_token_tolerance':tolerance, 'comparisons':comparisons,
            'limitation':'Matched reported tokens are not matched hidden model compute. Descriptive paired totals are not statistical proof, and unresolved grades remain visible. Fixture runs do not establish real-model effectiveness.'}
