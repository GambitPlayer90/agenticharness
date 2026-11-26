# AARSA 7.0.0 — release notes

V7 consolidates the V6.1 source tree rather than replacing the runtime. The new policy is opt-in (`--policy contextual` or `/policy contextual`); classic remains the compatibility default. Use it with adaptive, balanced, deep or extreme mode and the generational schedule. This selection invokes the continuous V7 scheduler instead of ordinary generational execution. The independently selectable classic RSA, pipelined, ODSA, text and V6 policies remain useful controls. No claim of proven superiority is made.

## Start

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
aarsa --demo --workspace examples --policy contextual run 'Inspect the example files' --mode adaptive
# Configure a real provider first; opt in to authorized local execution:
aarsa --domain security --local-tools --policy contextual
```

Use `/audit` for the local investigation, `/compute` for allocation and observed progress, `/archive` for behavior cells, `/properties` for the property laboratory, `/jobs` for managed jobs, and `/coverage` for physical source observations. `/policy classic` returns to the established controller on the next task. `examples/v7-local-audit.toml` is an explicit configuration example; review its trusted execution permissions and replace the provider placeholder before use. `--demo` is offline fixture mode and cannot enable local command execution.

## Allocation and investigation

- `contextual_policy.py`: seeded posterior sampling with separate local-context and pooled family statistics; family pooling excludes the context's own observations. Unknown correctness labels do not disable selection. Separate binary gate observations model dependency satisfaction rather than conflating it with magnitude of marginal progress. Lookahead is bounded (1–3 steps, 2–24 frontier proposals) and integrates contingent follow-ups. The proxy utility is not a probability of discovering a vulnerability, nor a theorem of optimal allocation.
- `investigation_v7.py`: candidate-owned validated source spans, source-linked research records, checked traces and completed command observations contribute marginal progress; repeated/overlapping reads and duplicate structured observations do not earn full repeated credit. The shared ledger is scoped to the session. Source-read prerequisites unlock real property-directed follow-ups. Unresolved questions, challenges, experiment diagnosis and independent recombination are additional action families. Optional model-guided ODSA-inspired decisions use the same budgeted dispatch path and a bounded step allowance; an acceptance becomes a challenge rather than terminating a multi-finding investigation.
- `adaptive_v7.py`: durable dispatch records, pending-outcome recovery, recorded gates and observations, and reconciliation of projected worker costs with durable charged/reserved inference. The original hard global call/token/time/dollar limits remain authoritative. Costs include scoped worker, scout, reviewer and orchestrator model calls. Estimates are learned after observed rollouts; local CPU and memory are not currently part of the statistical allocator. Timing is wall-clock, not CPU time.
- The bounded behavior archive uses actual source regions and methods, quality competition and multiple distinct elites per cell. Stagnation triggers independent recovery variants. Descriptors remain coarse and hand-designed; this is not a learned MAP-Elites descriptor model or a semantic-entropy estimator.
- The specialist guidance connects obligations, writers, guards, consumers, cross-component dependencies and discriminating experiments. The property laboratory and original verification machinery remain central. No source read, detector hint, checked trace, passing test, agreement or progress score is sufficient to establish a vulnerability.

## Local experiments

The existing managed experiment interface now reports transmitted effective configuration. Foundry managed plans apply `runs`, independent `invariant_runs`, `sequence_length`, `workers`, `seed` and `shrink_limit` through the CLI and restricted environment overrides. `experiment prepare` records requested configuration and explicitly lists parameters without a corresponding adapter setting. Replay retains the applied environment. These records attest to supplied flags/environment, not every setting ultimately selected by a particular compiler/tool version or inline override.

Halmos structured test exit codes, bounded Medusa explicit result markers, Slither JSON and SARIF detector hints are normalized without silently converting a nonzero exit into a finding. The Slither managed plan emits a source-mapped artifact. Wake SARIF can be supplied through the raw adapter; it is not a full Wake semantic IR integration. Raw evidence and artifacts remain available for independent interpretation. `experiment diagnose` exposes campaign-specific next steps and coverage gaps; inherited campaign evidence is accessible only where the command observation is authorized. Tool results remain bounded observations.

Example model tool parameters (within a permitted local audit):

```json
{"op":"prepare","tool":"foundry","target":"test/Counter.t.sol","runs":73,"invariant_runs":37,"sequence_length":19,"workers":2,"seed":10,"shrink_limit":5000}
```

Run the resulting plan with `{"op":"run_plan","id":"<plan ID>"}`. Use `{"op":"diagnose","id":"<campaign ID>"}` to inspect follow-up options. `scripts/v7_foundry_smoke.py` exercises a benign real Forge campaign if installed; it requires no API credentials or RPC, but Forge may need to fetch its compiler. External tool availability, compatible versions and project compilation remain the operator's responsibility. Adapters intentionally do not download toolchains automatically.

## Multi-finding evaluation

A benchmark task may set `grader.expected_root_causes` to distinct withheld root IDs. The grader receives a JSON packet via `{findings}` or `AARSA_FINDINGS`, one per eligible reported candidate variant, together with its reconstructed checkout and answer. For every packet claim, return exactly one JSON assessment:

```json
{"assessments":[{"claim_id":"F-...","verdict":"accepted","root_cause":"ROOT-01","rationale":"Independent check matched the fixture."}]}
```

Use `rejected` or `unresolved` with no root ID when appropriate. Accepted claims must map to the withheld known root catalogue. Omitted or malformed assessments are unresolved; duplicate root causes count once. The summary reports root recall, rejected/unresolved claims, duplicates, and precision bounds. A strict task pass requires all expected roots and no rejected or unresolved claims. The grader is user-owned, not an LLM judge. It runs after investigation, never providing labels to the active run. Grader duration is reported separately. Keep grader and workspace physically separate and use sandbox mode for withheld tests: trusted mode is not secure isolation. A known-root benchmark cannot by itself adjudicate previously unknown bugs or certify complete real-world coverage.

## Scope and unresolved work

The core classic RSA architecture, provider interfaces, property laboratory, evidence integrity, and prompt_toolkit frontend are retained. V7 introduces new integrated mechanics, but not a replacement static analyzer, a fully learned reasoning-attractor model, or a process supervisor independent of the active agent. The primary and worker runtime paths remain distinct. Managed jobs are trajectory-owned; resource and cancellation semantics remain those of the original runtime, not cgroup-wide CPU/memory/disk containment. Real EVM tool validation and live-model comparisons are required before making performance or comprehensive integration claims. Do not use a fixture binary as evidence that the corresponding real tool works. See V7-VALIDATION.md.

References for adapter development: [Forge test CLI](https://getfoundry.sh/forge/reference/test/), [Foundry invariant configuration](https://getfoundry.sh/config/reference/testing/), [Medusa CLI documentation](https://secure-contracts.com/program-analysis/medusa/docs/src/cli/fuzz.html), [Halmos source](https://github.com/a16z/halmos), [Slither JSON output](https://github.com/crytic/slither/wiki/JSON-output). Installed tool versions determine the actual supported interfaces.
