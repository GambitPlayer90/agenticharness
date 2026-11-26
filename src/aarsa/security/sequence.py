"""Bounded mutation of structured attacker sequences."""
from __future__ import annotations

from .models import AttackStep


def _typed(steps):
    return [step if isinstance(step,AttackStep) else AttackStep.model_validate(step) for step in steps]


def variants(steps: list[AttackStep], *, max_variants: int = 32) -> list[list[AttackStep]]:
    steps=_typed(steps)
    if not 1 <= max_variants <= 256:
        raise ValueError("max_variants must be 1..256")
    result: list[list[AttackStep]] = []
    for index in range(len(steps)):
        candidate = steps[:index] + steps[index + 1:]
        if candidate:
            result.append(candidate)
    for index in range(max(0, len(steps) - 1)):
        candidate = list(steps)
        candidate[index], candidate[index + 1] = candidate[index + 1], candidate[index]
        result.append(candidate)
    if steps:
        result.append([*steps, *steps])
    unique = {}
    for candidate in result:
        key = tuple((step.action, step.actor, step.precondition, step.expected_transition) for step in candidate)
        unique.setdefault(key, candidate)
    return list(unique.values())[:max_variants]


def beam_variants(steps, *, beam_width: int, max_depth: int) -> list[list[AttackStep]]:
    """Bounded structural beam over semantic intents, not executable proof.

    The beam keeps deletion/minimization, local reorderings and one repeated
    prefix. Concrete EVM calls require a separate materialization record.
    """
    if not 2<=beam_width<=128:raise ValueError("beam_width must be 2..128")
    if not 1<=max_depth<=64:raise ValueError("max_depth must be 1..64")
    seed=_typed(steps)[:max_depth]
    if not seed:return []
    pool=[seed,*variants(seed,max_variants=min(256,beam_width*4))]
    # Extend with bounded prefixes rather than unbounded doubling.
    for size in range(1,min(len(seed),max_depth-len(seed))+1):
        pool.append((seed+seed[:size])[:max_depth])
    unique={}
    for sequence in pool:
        if not sequence or len(sequence)>max_depth:continue
        key=tuple((x.action,x.actor,x.precondition,x.expected_transition) for x in sequence)
        unique.setdefault(key,sequence)
    # Prefer shorter distinguishing sequences; stable lexical order makes replay
    # and benchmark runs deterministic.
    return [row for _,row in sorted(unique.items(),key=lambda item:(len(item[1]),item[0]))[:beam_width]]

