"""V8 evidence accounting. Scores are process proxies, never correctness labels.

Use saturating marginal credits; repeated checks of one recorded property and
mere command completions cannot repeatedly buy the same progress reward.
"""
from __future__ import annotations
from .investigation_v7 import measure as measure_v7
from .store import digest, dumps


def revisit_key(action):
    # Stable across changed parent IDs; retain operator, domain and niche.
    return 'v8:' + digest(dumps([action.domain, action.operator, action.niche]).encode())[:32]


def measure(observed, ledger):
    seen_properties = set(ledger.get('v8_checked_properties', []))
    seen_kinds = set(ledger.get('v8_record_kinds', []))
    fresh_records = {k:v for k,v in observed['records'].items() if k not in ledger['records']}
    feedback = measure_v7(observed, ledger)
    new_properties = {r['property'] for r in fresh_records.values() if r.get('kind')=='trace_check' and r.get('property')} - seen_properties
    kinds = {r['kind'] for r in fresh_records.values() if r.get('kind') not in ('trace_check', 'experiment_observation')}
    new_kinds = kinds - seen_kinds
    ledger['v8_checked_properties'] = sorted(seen_properties | new_properties)
    ledger['v8_record_kinds'] = sorted(seen_kinds | kinds)
    # Source reads remain a small coverage signal, even for small files.
    # A trace can be useful whether it holds or fails. Do not reward a violation
    # more than a negative control. Never count it as a validated finding.
    coverage = min(.10, feedback['new_lines'] / 500)
    breadth = min(.10, .05 * len(new_kinds))
    checks = min(.35, .25 * len(new_properties))
    # Merely completing another tool command is not a reward in V8.
    protected = .8 if feedback['new_protected_oracle'] else 0.
    feedback.update(score=min(1., coverage+breadth+checks+protected),
                    components={'coverage':coverage,'record_breadth':breadth,'new_checked_properties':checks,'protected_oracle':protected},
                    new_checked_properties=len(new_properties), new_record_kinds=sorted(new_kinds), reward_version=8)
    return feedback
