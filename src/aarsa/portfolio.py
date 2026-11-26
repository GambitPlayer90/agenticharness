"""Finite-horizon, diverse computation planning for general research tasks.

Exact dynamic programming over the retained frontier, with dependency outcomes
and diminishing returns for repeated niches. Costs and statistical progress
samples are external inputs. This optimizes a proxy, not correctness.
"""
from __future__ import annotations
from collections import defaultdict, deque
from functools import lru_cache


def breadth_order(rows, key):
    """Rank-first round-robin: retain diverse groups before duplicates."""
    groups = defaultdict(deque)
    for row in rows:
        groups[key(row)].append(row)
    ordered = []
    pending = deque(groups.values())
    while pending:
        q = pending.popleft(); ordered.append(q.popleft())
        if q:
            pending.append(q)
    return ordered


def plan_scores(frontier, rows, headroom, ready, horizon, objective):
    if not 1 <= horizon <= 3 or len(rows) > 24:
        raise ValueError('portfolio horizon/frontier outside bounded planner')
    keys = tuple(sorted(headroom))
    costs = [tuple(getattr(r[1], k, 0) for k in keys) for r in rows]
    budget = tuple(headroom[k] for k in keys)
    niches = [(r[0].action.domain, r[0].action.niche) for r in rows]
    by_id = {r[0].id: i for i,r in enumerate(rows)}
    def feasible(i, left):
        return all(v is None or c <= v for c,v in zip(costs[i],left))
    def consume(i,left):
        return tuple(None if v is None else v-c for c,v in zip(costs[i],left))
    def value(i, depth, left, facts, used):
        p, _, prob, reward, penalty, _, _, gate = rows[i]
        repetitions = sum(1 for j in range(len(rows)) if used & (1 << j) and niches[j] == niches[i])
        # Exact duplicates already excluded. Distinct alternatives within one
        # niche can still be useful but compete against unexplored directions.
        reward /= 1 + repetitions
        remaining = consume(i,left); updated = used | (1 << i)
        if depth == 1:
            future = 0.
        else:
            failure = best(depth-1,remaining,facts,updated)
            success = best(depth-1,remaining,facts | frozenset((p.unlock,)),updated) if p.unlock and p.unlock not in facts else failure
            future = gate*success + (1-gate)*failure
            if objective == 'first_success':
                future *= 1-prob
        return prob*reward - penalty + .85*future
    @lru_cache(maxsize=100_000)
    def best(depth,left,facts,used):
        return max(0., max((value(i,depth,left,facts,used) for i,r in enumerate(rows)
            if not used & (1 << i) and (not r[0].dependency or r[0].dependency in facts) and feasible(i,left)),default=0.))
    scores = [(value(by_id[r[0].id],horizon,budget,frozenset(ready),0),r) for r in frontier]
    scores.sort(key=lambda item: (-item[0],item[1][0].id))
    info = best.cache_info()
    return scores, {'algorithm':'memoized_contingent_portfolio', 'horizon':horizon,
                    'retained_actions':len(rows),'retained_niches':len(set(niches)),
                    'cache_states':info.currsize,'cache_hits':info.hits,
                    'limitation':'Exact search on a bounded, breadth-pruned sampled frontier; not a global optimum or correctness model.'}
