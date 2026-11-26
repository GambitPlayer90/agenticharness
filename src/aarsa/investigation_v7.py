"""V7 investigation feedback, behavior archive and live dependency frontier.

The observations are local and provenance checked. Coverage, a recorded
property, or a completed experiment are progress, not a vulnerability verdict.
"""
from __future__ import annotations
from collections import Counter
from dataclasses import dataclass
from .store import digest, dumps
from .evolution import eligible
from .metareasoning import InvestigationAction, Cost
from .contextual_policy import Proposal
from .semantic_archive import structural_id
from .coverage import merge_intervals


def identity(*parts):
    return digest(dumps(parts).encode())[:32]


def own(e, candidate):
    return e.worker == candidate or e.worker.startswith(candidate + '/scout-') or e.worker == 'verify/' + candidate


def observation(store, candidate, review):
    from .property_lab import _source, validate_derived
    from .experiments import interpret
    from .property_lab import validate_command
    baseline = store.meta('baseline', {})
    scope = set((store.meta('audit_scope') or {}).get('paths', baseline))
    spans = {}
    records = {}
    methods = set()
    evidence = []
    integrity = eligible(candidate, review) and not (review and review.integrity_status == 'fail')
    if not integrity:
        return {'spans': {}, 'records': {}, 'experiments': {}, 'methods': [], 'evidence': [], 'eligible': False, 'oracle': False}
    ids = set(candidate.evidence)
    if review:
        ids.update(x['id'] for x in review.experiments_observed + review.checks if isinstance(x, dict) and 'id' in x)
    for ident in sorted(ids):
        try:
            e = store.evidence(ident)
            if not own(e, candidate.id):
                continue
            if e.kind == 'source':
                span = _source(store, baseline, ident)
                if span and span['path'] in scope:
                    spans.setdefault(span['path'], []).append([span['start'], span['end']]); methods.add('source'); evidence.append(ident)
            elif e.kind in ('research_record', 'property_check'):
                body = validate_derived(store, e, baseline, ids)
                kind = body['kind']
                if kind == 'trace_check':
                    # Property identity + exact checked trace, no textual novelty credit.
                    key = identity(kind, body['property_fingerprint'], body['trace_artifact'], body['state'])
                    records[key] = {'kind': kind, 'id': ident, 'property': body['property_fingerprint']}
                elif body.get('source_spans') and any(s['path'] in scope for s in body['source_spans']):
                    # Do not reward arbitrary rewording or a new model-generated claim.
                    key = identity(kind, sorted({(s['path'], s['sha'], s['start'], s['end']) for s in body['source_spans']}), body.get('relation'))
                    records[key] = {'kind': kind, 'id': ident}
                elif kind == 'experiment_observation' and any(x['completed'] for x in body.get('executions', [])):
                    key = identity(kind, sorted((x['state_before'], x['stdout_artifact'], x['exit_code']) for x in body['executions'] if x['completed']))
                    records[key] = {'kind': kind, 'id': ident}
                else:
                    continue
                methods.add(kind); evidence.append(ident)
        except (KeyError, ValueError, OSError, RuntimeError, TypeError, AttributeError, RecursionError):
            continue
    experiments = {}
    for row in store.meta('v6/campaigns/' + candidate.id, []):
        if row.get('status') not in ('counterexample_candidate', 'tests_passed_observed', 'solver_sat', 'solver_unsat', 'static_observations','symbolic_tests_passed_bounded','property_results_observed') or row.get('command') not in ids:
            continue
        try:
            e = store.evidence(row['command'])
            validate_command(store, e)
            if not own(e, candidate.id) or e.meta.get('state_before') != row.get('state_before') or row.get('changed_production'):
                continue
            key = identity(row['tool'], row.get('property'), e.meta['state_before'], e.meta['stdout_artifact'], row['status'])
            experiments[key] = {'id': row['id'], 'tool': row['tool'], 'status': row['status'], 'property': row.get('property'), 'command': e.id}
            methods.add('experiment:' + row['tool']); evidence.append(e.id)
        except (KeyError, ValueError, RuntimeError, OSError, TypeError):
            continue
    return {'spans': {p: merge_intervals(ranges) for p, ranges in spans.items()}, 'records': records,
            'experiments': experiments, 'methods': sorted(methods), 'evidence': sorted(set(evidence)), 'eligible': True,
            'oracle': bool(review and review.oracle_protected and review.oracle_pass and review.integrity_status == 'pass' and review.applicability_status == 'pass')}


def line_count(ranges):
    return sum(b - a + 1 for a, b in ranges)


def measure(observed, known):
    """Marginal, bounded reward on a session-wide observation ledger."""
    new_lines = 0
    for path, ranges in observed['spans'].items():
        old = known['spans'].get(path, [])
        joined = merge_intervals(old + ranges)
        new_lines += line_count(joined) - line_count(old)
        known['spans'][path] = joined
    new_records = {k: v for k, v in observed['records'].items() if k not in known['records']}
    new_experiments = {k: v for k, v in observed['experiments'].items() if k not in known['experiments']}
    known['records'].update(new_records); known['experiments'].update(new_experiments)
    kinds = Counter(v['kind'] for v in new_records.values())
    new_oracle = observed['oracle'] and not known.get('oracle', False)
    known['oracle'] = known.get('oracle', False) or observed['oracle']
    # Weak source navigation reward; stronger validated relational observations.
    # Saturation limits incentives to produce large counts of low-value records.
    score = min(1., min(.20, new_lines / 400) + min(.20, .05 * sum(kinds.values()))
                + min(.35, .25 * kinds['trace_check'] + .12 * kinds['experiment_observation'])
                + min(.35, .2 * len(new_experiments)) + .8 * new_oracle)
    return {'score': score, 'new_lines': new_lines, 'new_records': dict(kinds), 'new_experiments': len(new_experiments),
            'new_protected_oracle': bool(new_oracle), 'observation_ids': observed['evidence'], 'is_correctness_label': False}


def empty_ledger():
    return {'spans': {}, 'records': {}, 'experiments': {}, 'oracle': False}


def behavior_archive(pool, observations, reviews, capacity=3):
    """Bounded quality competition by observable behavior descriptors.

    Multiple elites per cell retain divergent observations. Descriptors are
    deliberately coarse; no claim equivalence or semantic entropy is implied.
    """
    cells = {}
    for c in pool:
        o = observations.get(c.id)
        if not o or not o['eligible'] or not eligible(c, reviews.get(c.id)):
            continue
        paths = sorted(o['spans'])
        components = sorted({p.rsplit('/', 1)[0] if '/' in p else p for p in paths}) or ['unlocalized']
        behavior = 'experiment' if o['experiments'] else 'property' if o['records'] else 'source' if paths else 'reasoning'
        quality = (int(o['oracle']), len(o['experiments']), sum(v['kind'] == 'trace_check' for v in o['records'].values()),
                   min(10, len(o['records'])), min(500, sum(line_count(x) for x in o['spans'].values())), int(c.status == 'complete'))
        signature = identity(o['spans'], sorted(o['records']), sorted(o['experiments']), sorted(structural_id(h.claim, context=sorted(h.assumptions)) for h in c.hypotheses), c.changes, c.answer if not c.hypotheses else '')
        for component in components[:16]:
            key = dumps([component, behavior])
            cell = cells.setdefault(key, [])
            if any(x['signature'] == signature for x in cell):
                continue
            cell.append({'candidate': c.id, 'signature': signature, 'quality': list(quality), 'behavior': behavior, 'component': component, 'parents': c.parents})
            cell.sort(key=lambda x: (tuple(x['quality']), x['candidate']), reverse=True)
            del cell[capacity:]
    return cells


def frontier(store, cfg, pool, reviews, providers, archive, ledger, gates, attempts, sequence):
    from .adaptive_v6 import provider_key
    from .evolution import eligible
    security = cfg.cartridge in ('security', 'solidity')
    ready = [c for c in pool if eligible(c, reviews.get(c.id)) and (not cfg.verify.enabled or (c.id in reviews and reviews[c.id].integrity_status == 'pass' and reviews[c.id].applicability_status == 'pass'))]
    by_id = {c.id: c for c in ready}
    scope = (store.meta('audit_scope') or {}).get('paths', [])
    targets = list(scope) if security and scope else ['Original task: independent interpretation', 'Alternative explanation or approach']
    # Prefer not-yet-observed source; rotate among otherwise equal targets.
    targets = sorted(targets, key=lambda t: (t in ledger['spans'], identity(cfg.rsa.seed, sequence // 2, t)))[:max(8, cfg.policy.max_proposals)]
    semantic_targets=[];exploit_candidates=[]
    if security and cfg.policy.kind=='contextual_v9':
        # Build only from pinned, source-matched artifacts. The lightweight
        # adapter grants no checkout, execution, network or mutable authority.
        from types import SimpleNamespace
        from .security_graph import build
        snapshot=store.meta('baseline',{})
        adapter=SimpleNamespace(store=store,workspace=SimpleNamespace(baseline=lambda:snapshot))
        try:
            graph=build(adapter);semantic_targets=graph.get('semantic_targets',[])[:cfg.policy.max_proposals]
            exploit_candidates=graph.get('exploit_candidates',[])[:cfg.policy.max_proposals]
        except (ValueError,KeyError,TypeError,AttributeError,RecursionError):semantic_targets=[];exploit_candidates=[]
    proposals = []
    for p in providers:
        key = provider_key(p)
        c = p.config
        # Expected rollout rather than one call. Limit estimates for deliberately
        # small sessions; all individual calls still reserve against hard caps.
        calls = max(1, min(3, cfg.context.max_turns, cfg.budget.calls // 4 or 1))
        inputs = min(cfg.context.initial_tokens, max(2048, cfg.budget.tokens // max(2, calls * 2)))
        outputs = cfg.budget.role_output_tokens.get('worker', cfg.budget.output_tokens)
        cost = Cost(calls=calls, tokens=calls * (inputs + outputs), dollars=calls * (inputs * (c.input_price_per_million or 0) + outputs * (c.output_price_per_million or 0)) / 1e6)

        def add(operator, target, parents=(), *, niche, context, dependency=None, unlock=None, importance=1.,review_target=None):
            a = InvestigationAction(operator=operator, target=target[:4000], parents=tuple(parents), provider=key,
                                    domain=cfg.cartridge, cost=cost, niche=niche,
                                    prerequisites=(dependency,) if dependency else (), produces_on_success=(unlock,) if unlock else (),
                                    review_target=review_target)
            proposals.append(Proposal(a, tuple(context), dependency, unlock, importance))

        for t in targets:
            gate = 'source:' + identity(t)
            is_path = t in scope
            add('discover', ('Inspect pinned source region ' + t + '; identify its obligations and record exact evidence.') if is_path else t,
                niche='discover:' + t, context=('source' if is_path else 'task', 'unseen' if t not in ledger['spans'] else 'observed'),
                unlock=gate if is_path else None, importance=1.15 if t not in ledger['spans'] else .8)
            if is_path:
                parent = gates.get(gate)
                if not parent or parent in by_id:
                    # A real contingent action. Its parent becomes materialized
                    # only after an eligible candidate reads this exact region.
                    add('refine', 'Develop a source-grounded property and distinguish alternative explanations in ' + t,
                        (parent,) if parent else (), niche='property:' + t, context=('source', 'property'), dependency=gate,
                        importance=1.25)
        for target in semantic_targets:
            loc=target.get('location',{});where=(loc.get('path','')+(':'+str(loc['line']) if loc.get('line') else '')).strip(':')
            add('discover', (target['question']+' Inspect exact pinned source'+(' at '+where if where else '')+'. Record competing explanations, applicability conditions and a discriminating control.'),
                niche=target['id'], context=('semantic_surface',target['kind'],str(target['priority'])),
                importance=1.0+min(.5,.1*target['priority']))
        for plan in exploit_candidates:
            mutation=plan.get('selected_mutation') or 'primary mutation'
            add('discover', ('Test the compiler-grounded exploit hypothesis family '+plan['family']+' using '+mutation+'. '+plan['oracle']+' Preserve the shortest replayable prefix, exact state/value deltas, and the paired negative control. Do not promote the static plan without execution.'),
                niche=plan['id'],context=('exploit_synthesis',plan['family'],mutation),
                importance=1.0+min(.5,.1*plan.get('priority',3)))
        for cand in ready[-cfg.rsa.max_population:]:
            scale_reviews={}
            if security and cfg.policy.kind=='contextual_v9':
                from .security_scale import feedback_key
                from .security_observations import review_context
                from .property_lab import validate_command
                ids=set(cand.evidence)
                for observation in store.meta(feedback_key(cand.id), [])[-32:]:
                    command=observation.get('command')
                    if command not in ids or observation.get('worker')!=cand.id:continue
                    try:
                        e=store.evidence(command);validate_command(store,e)
                        if not own(e,cand.id) or e.meta.get('baseline_sha')!=observation.get('baseline'):continue
                    except (KeyError,ValueError,TypeError,OSError,RuntimeError):continue
                    scale_reviews[observation['campaign']]=observation
                for campaign_id,observation in list(scale_reviews.items())[-3:]:
                    add('verify', 'Review recorded local experiment '+campaign_id+' ('+observation['outcome']+'). '+review_context(observation),
                        (cand.id,),niche='security-review:'+campaign_id,context=('security_review',observation['outcome']),importance=1.2)
                # Promotion reviews target one exact complete support bundle.
                # The candidate must own every cited evidence ID; otherwise a
                # recombination/descendant is needed before review is feasible.
                try:
                    from .security import ledger as security_ledger
                    for projection in security_ledger.hypotheses(store,worker=cand.id):
                        raw=security_ledger.record(store,projection.id)
                        for bundle in security_ledger.support_bundles(store,raw,worker=cand.id):
                            if not set(bundle['evidence_ids'])<=set(cand.evidence):continue
                            if security_ledger.bundle_review_state(store,projection.id,bundle['bundle_digest'],worker=cand.id)=='supported':continue
                            add('verify','Adversarially review exact V13 support bundle '+bundle['bundle_digest']+' for hypothesis '+projection.id+'.',
                                (cand.id,),niche='security-review:'+bundle['bundle_digest'],context=('security_review','complete_bundle'),
                                importance=1.5,review_target=bundle['bundle_digest'])
                except (ImportError,KeyError,ValueError,TypeError,AttributeError):pass
            # Independent challenge/reproduction uses a fresh checkout and the
            # existing parent evidence, never automatically applies parent edits.
            qs = list(dict.fromkeys(cand.open_questions + [h.claim for h in cand.hypotheses if h.status == 'open']))
            for q in qs[:3]:
                add('refine', q, (cand.id,), niche='question:' + structural_id(q), context=('question', 'evidence' if cand.evidence else 'no_evidence'), importance=1.1)
            for h in [h for h in cand.hypotheses if h.status == 'supported'][:2]:
                add('verify', 'Independently challenge the specification, applicability, and controls for: ' + h.claim,
                    (cand.id,), niche='challenge:' + structural_id(h.claim), context=('claim', 'supported_worker_only'), importance=1.25)
            for row in store.meta('v6/campaigns/' + cand.id, [])[-3:]:
                if row['id'] in scale_reviews:continue
                if row.get('status') in ('timeout', 'no_test_results', 'incomplete_output', 'nonzero_uninterpreted', 'tool_test_error', 'incomplete_test_results', 'counterexample_candidate', 'tests_passed_observed','incomplete_symbolic_results','symbolic_tests_passed_bounded','property_results_observed','static_observations'):
                    add('refine', 'Review local campaign ' + row['id'] + ' (' + row['tool'] + ': ' + row['status'] + '). Inspect its evidence; select a discriminating follow-up, control, or narrower experiment.',
                        (cand.id,), niche='campaign:' + row['id'], context=('campaign', row['status']), importance=1.2)
        selected = []
        for cell in archive.values():
            for row in cell:
                cid = row['candidate']
                if cid in by_id and cid not in selected:
                    selected.append(cid); break
        # Complementary behavior cells first, then recent valid trajectories.
        for cand in reversed(ready):
            if cand.id not in selected:
                selected.append(cand.id)
        if selected and cfg.rsa.orchestration_steps:
            # One model-guided allocation decision as a computation operation,
            # rather than invoking a separate uncontrolled scheduler.
            original=cost
            cost=Cost(calls=cost.calls+1,tokens=cost.tokens+inputs+min(1024,outputs),dollars=cost.dollars+(inputs*(c.input_price_per_million or 0)+min(1024,outputs)*(c.output_price_per_million or 0))/1e6)
            add('orchestrate','Select a useful independent or complementary investigation from the eligible frontier.',tuple(selected[:min(12,cfg.rsa.max_population)]),niche='orchestrate',context=('orchestrator','eligible_pool'),importance=1.05)
            cost=original
        if len(selected) >= 2 and cfg.rsa.parents >= 2:
            # Deterministic seeded rotation avoids one permanent elite parent set.
            import random
            rng = random.Random(cfg.rsa.seed + sequence)
            rng.shuffle(selected)
            parents = tuple(selected[:cfg.rsa.parents])
            add('recombine', 'Reconcile independent observations, examine compatibility of their assumptions and preserve dissent.', parents,
                niche='composition:' + identity(*sorted(parents)), context=('composition', 'multi_parent'), importance=1.2)
    return proposals
