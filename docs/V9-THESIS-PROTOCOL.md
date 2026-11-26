# V9 thesis protocol additions

Use this together with `V8.1-THESIS-PROTOCOL.md`.

## Freeze the semantic environment

Before pilot data collection, retain:

1. the AARSA archive hash and exact revision;
2. provider/model identifiers and endpoint configuration;
3. source, build-info and grader identities;
4. `toolchain.json` from `scripts/v9_real_toolchain_smoke.py --require forge solc slither`;
5. compiler, Foundry, analyzer and Python dependency versions;
6. the exact policy, assigned budgets, permissions and scope.

Compiler-bound semantic targets are part of the intervention for `contextual_v9`. Compare against `contextual_v81` as the nearest planner control, and against classic RSA/direct/best-of-N as preregistered baselines. Do not silently provide build-info to only one condition unless the research question explicitly studies that full-system difference.

## Finding adjudication

Predefine a root-cause rubric. A `finding` record is a submitted hypothesis, not a positive label. A `reproduction` record is candidate evidence, even when both commands complete and the outputs differ. Independent graders or reviewers must determine:

- source and deployment applicability;
- attacker control and reachability;
- violated specification or obligation;
- impact and duplicate root-cause identity;
- whether the positive/negative pair is actually discriminating;
- whether a fresh reconstruction reproduces the behavior.

Retain rejected and unresolved claims. Use clean contracts to measure false positives. Report root-cause recall, claim-level precision bounds, unresolved claims, completion, assigned budgets, reported tokens, wall time and tool failures.

## Minimum interpretation gate

`evidence_readiness` defaults to at least ten distinct task clusters, two modes, real providers, at least 80% completed rows, complete security grades for completed rows, at least one clean control, reported usage and explicit unresolved counts. This is a reporting guard, not a sample-size calculation. Preregister power or precision targets from an independent pilot and use more clusters when variability requires it.

Do not describe a result as 9/10, state of the art, autonomous-auditor quality or superior test-time scaling solely because the readiness gate passes.

