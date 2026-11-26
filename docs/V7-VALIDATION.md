# V7.0.0 validation

Baseline: supplied AARSA 6.1.0 archive, SHA-256 `c68be84056e19ff60a2a7a9762bfd123135b692175aaa76d90a3fd4c8404fc44`. The baseline archive integrity check passed; no original tracked file was removed. All Python source modules compile.

## Acceptance tests

Final corrected full regression suite (`PYTHONPATH=src python -m pytest -q`): **256 passed, 1 skipped in 71.95 seconds**, exit code 0. The optional legacy frontend test is skipped.

Eight added regression tests cover contextual progress separate from correctness, contingent action planning, budget projection reconciliation, overlapping source-read deduplication, actual contextual dispatch and dependency gates, applied Foundry fixture parameters and replay, typed Medusa/Halmos fixture observations, and withheld multi-candidate root-cause evaluation.

The initial regression run detected a context-capacity failure caused by expanded specialist instructions. The guidance was compacted and the affected regression plus all eight new tests passed (9 passed in 7.74 seconds). The original pre-existing regression checks were not weakened to accommodate this fix.

The corrected wheel built with `python -m pip wheel . --no-deps --no-build-isolation`, installed into a separate target directory, and reported `AARSA 7.0.0`. The installed-wheel offline greeting finished with `conversation_complete`, one fixture call and zero generations. The installed-wheel contextual adaptive smoke finished with `policy_rollout_limit`, 79 fixture calls, eight dispatches, eight progress observations and zero pending dispatches. These are deterministic integration fixtures, not measurements of model reasoning, token efficiency or vulnerability discovery.

## Explicit limitations

Real Forge smoke could not run (exit 77: Forge unavailable). Medusa, Echidna, Halmos, Slither, Wake and Z3 were not installed. Tool compatibility has not been established against those real binaries. The manual Foundry workflow is provided for subsequent real-tool validation; its existence is not a passing result. No live-model or matched-compute benchmark was run. No physical-terminal compatibility matrix or process-supervisor resource stress test was performed. No public software license was selected on the owner's behalf.

V7 implements bounded contextual planning, heuristic progress feedback and behavior descriptors, not provably optimal metareasoning, fully learned quality-diversity or semantic entropy. The primary and worker paths are still distinct; long-running jobs are not a standalone durable supervisor. Full compiler/Slither/Wake semantic integration, stronger resource containment, real benchmark validation and broader UX validation remain open. See V7-RELEASE.md.
