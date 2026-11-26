# AARSA 9.0.0 — semantic thesis framework

V9 is a major research-infrastructure release. It strengthens the smart-contract investigation loop and the maintained terminal while preserving classic, Bayesian, V7, V8 and V8.1 controls. It is not a claim of 9/10 measured detection performance or a certified autonomous auditor.

## Implemented

### Compiler-bound security semantics

`protocol_graph` now retains source-located semantic events and derives explicit investigation surfaces for:

- external and low-level interactions;
- value and token movement;
- delegatecall boundaries;
- state writes ordered after external interaction;
- public/external state-sensitive entry points without a directly recognized authority signal;
- `tx.origin` dependencies.

Every target includes a deterministic identity, priority, exact source location, a concrete research question and an authority label stating that it is not a finding. Source ordering is not path feasibility. Dynamic dispatch, aliases, modifier behavior, proxy targets and exploitability remain unresolved until investigated.

### Semantic portfolio policy

`contextual_v9` retains V8.1's bounded diverse finite-horizon planner and adds semantic-surface proposals to the live frontier when source-matched compiler artifacts exist. The policy still optimizes evidence progress, not correctness. Classic RSA, direct, best-of-N, sequential, contextual V7/V8/V8.1 and ablations remain available for controlled comparison.

### Finding lifecycle

The research ledger adds two typed records:

- `finding`: a source-linked root-cause hypothesis with preconditions, impact, affected state and uncertainty;
- `reproduction`: exactly two distinct complete local command observations, ordered positive case then negative control, linked to a current finding.

The harness verifies baseline identity, checkout state, command-output integrity and record provenance. It records whether the two stdout artifacts differ. A paired reproduction is not independent validation, real-world exploitability or a submission-ready report. The adversarial reviewer receives a compact lifecycle inventory and is explicitly instructed to reconstruct applicability and rerun a discriminating case where permitted.

### Backend/frontend contract

Contextual policy state now has a validated, versioned `PolicyStateV1` snapshot while legacy keys remain transactionally mirrored for export compatibility. CLI, inline chat and the maintained prompt-toolkit terminal share the same `session.inspect` read models.

The terminal adds:

- `/semantics`: a compact priority/location view of semantic targets, surfaces, warnings and limitations;
- `/findings`: a provenance-preserving browser for finding and reproduction records;
- `contextual_v9` in policy completion and the policy picker;
- backend/frontend integration tests using a real read-only session and rendered prompt-toolkit dialog.

The semantic graph no longer attempts to populate its cache through a read-only UI connection.

### Evaluation and real-tool readiness

Benchmark output adds `evidence_readiness`. It rejects fixture/unknown-provider rows and reports explicit gates for task clusters, comparators, completion, security grading, clean controls, reported usage and unresolved-claim disclosure. Passing is only readiness for cautious interpretation, never a performance score.

`scripts/v9_real_toolchain_smoke.py` exercises installed `forge`, `solc` and `slither` on a harmless temporary contract and captures versions, commands, duration and bounded output. `.github/workflows/v9-security-toolchain.yml` provisions and runs these real tools on demand and on relevant changes. Local unit tests continue to use fixtures; CI output must be retained with thesis evidence.

## Known limits

- No complete alias, path, dispatch, proxy, EVM symbolic or economic model.
- No online security correctness label is inferred from coverage, records, semantic targets or model agreement.
- Real-tool smoke validates integration, not detector precision or recall.
- Empirical effectiveness still requires independently adjudicated, contamination-aware, multi-protocol experiments.
- The terminal is the maintained frontend; the optional historical Textual source remains compatibility-only.
- Trusted execution is not isolation. Validate Bubblewrap and the target kernel before handling withheld graders.

