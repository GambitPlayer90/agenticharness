"""Explicit budgeted investigation plans, separate from the population algorithm.

This is a transparent heuristic allocator, not a trained utility predictor. A
strict baseline ignores these plans. Resource limits are per rollout and every
model invocation still goes through the common durable budget.
"""
from dataclasses import dataclass, asdict
import math

@dataclass(frozen=True)
class WorkPlan:
    role: str
    turns: int
    actions: int
    output_tokens: int
    context_tokens: int
    focus: str | None = None
    def packet(self):return asdict(self)


def plan_worker(cfg, slot, width, blind, focus, generation, efficiency=0., stale=0):
    ctx=cfg.context;budget=cfg.budget
    maximum=budget.role_output_tokens.get('worker',budget.output_tokens)
    if not cfg.rsa.adaptive or not cfg.rsa.adaptive_roles or cfg.mode in ('direct','best_of','sequential','rsa'):
        return WorkPlan('baseline',ctx.max_turns,ctx.max_actions,maximum,ctx.max_tokens,focus)
    # Blind agents receive no previous discoveries or review verdicts. Varying
    # their budget is independent of the population's conclusions.
    if blind:return WorkPlan('blind',ctx.max_turns,ctx.max_actions,maximum,ctx.max_tokens)
    if focus:
        return WorkPlan('challenge' if stale else 'refine',ctx.max_turns,ctx.max_actions,maximum,ctx.max_tokens,focus)
    if generation==1 or stale or slot < max(1,math.ceil(width*cfg.rsa.exploration_fraction)):
        return WorkPlan('explore',max(1,math.ceil(ctx.max_turns*.75)),ctx.max_actions,max(256,math.ceil(maximum*.75)),max(ctx.initial_tokens,ctx.max_tokens//2))
    return WorkPlan('recombine',ctx.max_turns,ctx.max_actions,maximum,ctx.max_tokens)


def target_priority(target, attempts):
    # Repeatedly unsuccessful frontier entries lose priority. Preserve a route
    # to neglected minority targets rather than revisiting one claim forever.
    from .evolution import claim_id
    return float(target.get('weight',1))/(1+attempts.get(claim_id(target['claim']),0))**.5


def choose_target(targets, attempts, slot, pool):
    choices=[t for t in targets if t['candidate'] in pool]
    if not choices:return None
    choices.sort(key=lambda t:(-target_priority(t,attempts),t['candidate'],t['claim']))
    return choices[slot%min(len(choices),3)]
