"""Contextual, dependency-aware allocation for local investigations.

Progress and externally adjudicated correctness are separate random variables.
The controller uses posterior sampling and a bounded contingent planner over
actual frontier dependencies. All resource ceilings remain owned by Budget.
No policy score is a probability of finding a vulnerability.
"""
from __future__ import annotations
from dataclasses import dataclass, field
import math
import random
from .metareasoning import InvestigationAction, Cost, Outcome


@dataclass(frozen=True)
class Proposal:
    action: InvestigationAction
    context: tuple[str, ...]
    dependency: str | None = None
    unlock: str | None = None
    importance: float = 1.0
    turns: int | None = None

    @property
    def id(self):
        return self.action.id


@dataclass
class Statistics:
    n: int = 0
    total: float = 0.
    cost_sum: dict = field(default_factory=dict)

    def update(self, reward, cost):
        self.n += 1
        self.total += reward
        for k, v in cost.model_dump().items():
            self.cost_sum[k] = self.cost_sum.get(k, 0.) + v


class ContextualPolicy:
    def __init__(self, config, seed, history=(), labels=()):
        self.config = config
        self.seed = seed
        self.stats = {}
        self.gate_stats = {}
        self.labels = {}
        self.seen = set()
        for row in history:
            self.observe(row)
        # Calibration labels are not progress observations. They contribute only
        # a weak, separately disclosed prior preference for adjudicated utility.
        seen = set()
        for row in labels:
            a = InvestigationAction.model_validate(row['action'])
            o = Outcome.model_validate(row['outcome'])
            key = (o.action_id, o.candidate)
            if key in seen or o.label_source == 'unlabelled' or o.label == 'unknown':
                continue
            seen.add(key)
            s, n = self.labels.get(a.family, (0, 0))
            self.labels[a.family] = (s + int(o.label == 'success'), n + 1)

    @staticmethod
    def keys(action, context):
        return (('family', action.family), ('context', action.family, *context))

    def observe(self, row):
        a = InvestigationAction.model_validate(row['action'])
        o = Outcome.model_validate(row['outcome'])
        if o.action_id != a.id:
            raise ValueError('progress outcome/action mismatch')
        identity = (o.action_id, o.candidate)
        if identity in self.seen:
            return
        self.seen.add(identity)
        progress = row['progress']
        reward = float(progress['score'])
        if not math.isfinite(reward) or not 0 <= reward <= 1:
            raise ValueError('invalid progress score')
        for key in self.keys(a, tuple(row['context'])):
            self.stats.setdefault(key, Statistics()).update(reward, o.cost)
            if a.produces_on_success and type(progress.get("gate_satisfied")) is bool:
                self.gate_stats.setdefault(key, Statistics()).update(int(progress["gate_satisfied"]), o.cost)

    def posterior(self, proposal, *, gate=False):
        stats = self.gate_stats if gate else self.stats
        family, local = (stats.get(k, Statistics()) for k in self.keys(proposal.action, proposal.context))
        # Remove local samples from the family prior to avoid counting the same
        # data twice. Shrink sparse contexts towards related investigations.
        a, b = self.config.prior
        other_n = family.n - local.n
        other_sum = family.total - local.total
        strength = min(4., float(other_n))
        mean = (a + other_sum) / (a + b + other_n)
        return (a + local.total + strength * mean,
                b + local.n - local.total + strength * (1 - mean))

    def expected_cost(self, proposal):
        a = proposal.action
        family, local = (self.stats.get(k, Statistics()) for k in self.keys(a, proposal.context))
        if not family.n:
            return a.cost
        result = {}
        for k, floor in a.cost.model_dump().items():
            # Mean cost with two pseudo-observations from the conservative cold
            # start estimate; no artificial floor at the full rollout estimate.
            other_n = family.n - local.n
            prior = (2 * floor + family.cost_sum.get(k, 0) - local.cost_sum.get(k, 0)) / (2 + other_n)
            n = min(3, 2 + other_n)
            value = (n * prior + local.cost_sum.get(k, 0)) / (n + local.n)
            if k in ('calls', 'tokens'):
                value = max(1, math.ceil(value))
            result[k] = value
        return Cost(**result)

    def choose(self, proposals, headroom, *, sequence, available=(), attempts=None, active_niches=(), excluded=()):
        attempts = attempts or {}
        v81 = self.config.kind in ('contextual_v81','contextual_v9')
        v8 = self.config.kind in ('contextual_v8','contextual_v81','contextual_v9')
        if v8:
            from .investigation_v8 import revisit_key
        def attempt_count(p):
            return attempts.get(revisit_key(p.action) if v8 else p.id, 0)
        ready = frozenset(available)
        excluded = set(excluded)
        rng = random.Random(self.seed + sequence * 1000003)
        # Seeded sampling once per context preserves correlation for alternatives
        # with the same statistical family/context. No global cold-start switch.
        probs = {}
        gate_probs = {}
        rows = []
        seen_proposals = set()
        for p in sorted(proposals, key=lambda x: x.id):
            if p.id in excluded or (v81 and p.id in seen_proposals):
                continue
            seen_proposals.add(p.id)
            cost = self.expected_cost(p)
            if not cost.feasible(headroom):
                continue
            key = self.keys(p.action, p.context)[1]
            if key not in probs:
                alpha, beta = self.posterior(p)
                probs[key] = rng.betavariate(alpha, beta)
            probability = probs[key]
            alpha, beta = self.posterior(p)
            # Explicit novelty and revisit discount are utility choices, not
            # posterior observations. A niche is not a semantic equivalence class.
            s, n = self.labels.get(p.action.family, (0, 0))
            correctness_bonus = .15 * (s + 1) / (n + 2) if n else 0.
            reward = p.importance * (1 + correctness_bonus) / math.sqrt(1 + attempt_count(p))
            if p.action.niche in active_niches:
                reward *= .55
            penalty = self.config.cost_weight * sum(v / max(headroom[k], 1e-9) for k, v in cost.model_dump().items() if headroom.get(k) is not None)
            gate_probability = 0.
            if p.unlock:
                if key not in gate_probs:
                    gate_probs[key] = rng.betavariate(*self.posterior(p, gate=True))
                gate_probability = gate_probs[key]
            rows.append((p, cost, probability, reward, penalty, alpha, beta, gate_probability))
        # Preserve prerequisite-producing actions when pruning the frontier.
        # Rank ready alternatives independently from contingent alternatives.
        ready_rows = [r for r in rows if not r[0].dependency or r[0].dependency in ready]
        if not ready_rows:
            return None, {'reason': 'no_feasible_action'}
        rank = lambda r: (-(r[2] * r[3] - r[4]), attempt_count(r[0]), r[0].id)
        cap = self.config.max_proposals
        ready_rows.sort(key=rank)
        if v81:
            # Keep one representative per investigation niche before giving a
            # second slot to any niche. This avoids beam collapse during pruning.
            from .portfolio import breadth_order
            ready_rows = breadth_order(ready_rows, lambda r: (r[0].action.domain, r[0].action.niche))
        contingent = [r for r in rows if r[0].dependency and r[0].dependency not in ready]
        contingent.sort(key=rank)
        if v81:
            contingent = breadth_order(contingent, lambda r: (r[0].action.domain, r[0].action.niche))
        producers = {r[0].unlock for r in ready_rows[:cap]}
        contingent = [r for r in contingent if r[0].dependency in producers][:cap // 2]
        keep = max(1, cap - len(contingent))
        frontier = ready_rows[:keep]
        # Don't retain orphaned contingent nodes.
        producers = {r[0].unlock for r in frontier}
        rows = frontier + [r for r in contingent if r[0].dependency in producers]

        objective = self.config.objective
        if objective == 'auto':
            objective = 'distinct_findings' if frontier[0][0].action.domain in ('security', 'solidity') else 'first_success'
        # V8 first-success is a *first progress proxy*, not probability of
        # correctness. V7 retains its historical additive objective as control.
        def search(depth, budget, facts, used):
            if depth <= 0:
                return 0.
            return max(0., max((value(r, depth, budget, facts, used) for r in rows
                        if r[0].id not in used and (not r[0].dependency or r[0].dependency in facts)
                        and r[1].feasible(budget)), default=0.))

        def value(row, depth, budget, facts, used):
            p, cost, prob, reward, penalty, _, _, gate_prob = row
            left = cost.consume(budget)
            used = used | {p.id}
            # Distinct progress has diminishing marginal value. A branch can
            # unlock a real follow-up only when the observation meets its gate.
            failure = search(depth - 1, left, facts, used)
            success = search(depth - 1, left, facts | ({p.unlock} if p.unlock else set()), used)
            future = gate_prob * success + (1 - gate_prob) * failure
            if v8 and objective == 'first_success':
                future *= (1 - prob)
            return prob * reward + .85 * future - penalty

        if v81:
            from .portfolio import plan_scores
            scores, planning = plan_scores(frontier, rows, headroom, ready, self.config.lookahead, objective)
        else:
            scores = sorted(((value(r, self.config.lookahead, headroom, ready, set()), r) for r in frontier), key=lambda x: (-x[0], x[1][0].id))
            planning = {}

        score, row = scores[0]
        p, cost, prob, _, _, alpha, beta, gate_prob = row
        chosen = Proposal(p.action.model_copy(update={'cost': cost}), p.context, p.dependency, p.unlock, p.importance,p.turns)
        return chosen, {'reason': 'portfolio_contingent_selection' if v81 else 'contextual_contingent_selection', 'expected_utility': score,
                        'sampled_progress_probability': prob, 'sampled_gate_probability': gate_prob if p.unlock else None, 'progress_posterior': [alpha, beta],
                        'lookahead': self.config.lookahead, 'context': list(p.context),
                        'objective': objective if v8 else 'v7_additive_progress', 'reward_version': 8 if v8 else 7,
                        'planning': planning,
                        'contingent_nodes': sum(bool(r[0].dependency and r[0].dependency not in ready) for r in rows),
                        'scores': [{'id': r[0].id, 'operator': r[0].action.operator, 'utility': v,
                                    'progress_mean': r[5] / (r[5] + r[6])} for v, r in scores],
                        'note': 'Posterior is a fractional progress proxy, not a calibrated correctness probability.'}


def charge_cost(store, worker, seconds=0.):
    """Charge only exact worker and its nested scout/review labels, including reservations."""
    labels = ('worker/' + worker, 'scout/' + worker, 'review/' + worker, 'orchestrator/' + worker)
    query = ' OR '.join('(label=? OR substr(label,1,?)=?)' for _ in labels)
    params = tuple(v for label in labels for v in (label, len(label) + 1, label + '/'))
    n, tokens, dollars = store.db.execute('SELECT count(*),coalesce(sum(input+output),0),coalesce(sum(cost),0) FROM charges WHERE ' + query, params).fetchone()
    return Cost(calls=n, tokens=tokens, dollars=dollars, seconds=seconds)


def remaining_projection(head, active):
    """Deduct only not-yet-charged projected inference, not existing charges.

    Parallel wall-clock predictions overlap; elapsed time is already accounted
    for by Budget. Per-action duration is checked for feasibility.
    """
    result = dict(head)
    # Wall-clock time is already elapsed against Budget and workers run in
    # parallel. Per-action duration is checked for feasibility, not deducted.
    for predicted, charged in active:
        for key in ('calls', 'tokens', 'dollars'):
            if result.get(key) is not None:
                result[key] = max(0, result[key] - max(0, getattr(predicted, key) - getattr(charged, key)))
    return result
