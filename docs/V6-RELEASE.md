# V6.0.0 — Adaptive Metareasoning development release

## Scope

This source distribution extends V5.2 in place. It preserves the original
classic controller, RSA/ODSA, agent runtime, local skill packages, SQLite
sessions, native/structured provider transports and maintained prompt_toolkit
frontend. No API key or compiler/fuzzer executable is packaged. The new
allocation policy is experimental and the classic controller remains default.
This is an implementation increment, not a claim of full realization of every
item in the long-term V6 architectural proposal.

## Run

Install with `python3 -m pip install -e '.[dev]'` in a virtual environment, or
`pipx install .` in a user environment. Existing trusted provider configuration
continues to work. The new command-line flags precede the subcommand:

```sh
aarsa --local-tools --domain security --policy hybrid doctor
aarsa --local-tools --domain security --policy hybrid
```

In the TUI, `/audit TASK` starts the security research lane. `/domain general`
returns the next task to the general module; ordinary conversation remains
available regardless of module. `/policy classic`, `/policy bayesian`, and
`/policy hybrid` select the next task's allocation strategy. `/jobs`, `/compute`,
`/archive`, `/coverage`, `/properties` inspect saved or live session records.
`/tools` discovers local executables. `aarsa inspect SESSION jobs` (or `compute`,
`archive`, `coverage`) exposes the same records headlessly. Saved configurations
and older sessions load with classic policy defaults.

`--local-tools` is an explicit opt-in to unsandboxed trusted execution. It
allows Bash and a set of standard development/audit executable names. It does
not install or download the tools. The runner searches PATH and common tool
installation locations, plus `[tools].tool_dirs`. Commands execute within an
isolated candidate checkout but trusted processes are not confined to it.
The subprocess environment omits inherited credentials and uses a checkout HOME;
compiler caches, dependencies, virtual environments or package manager settings
may therefore need explicit project configuration. `--auto` instead uses
Bubblewrap (requires installation and kernel support), with specific permitted
commands and tool directory mounts. It cannot be combined with `--local-tools`.
No agent can elevate its own permissions. Do not use untrusted execution against
live third-party systems. Set `tools.timeout` and `budget.seconds` for longer
local campaigns. No live transactions or fund transfers are part of this workflow.

## Implementation

| Component | Implemented behavior |
|---|---|
| `metareasoning.py` | Typed actions, resource estimates, Beta-Bernoulli outcome families, explicit labels, bounded lookahead, cold-start hybrid fallback, dispatch audit trail. |
| `adaptive_v6.py` | Continuous independent/refinement/recombination rollout dispatch, multi-provider proposals, budget-aware eligibility, persisted outcomes and checkpoints. |
| `semantic_archive.py` | Token-structural identity (preserves operators and case), lexical retrieval, source/method cells, candidate ancestry and exact evidence signatures. |
| `security_graph.py` | Source-hash-matched Solidity compiler build-info AST declarations, syntactic references, storage layouts, possible read/write and unknown effects. |
| `experiments.py` | Managed local tool invocations, version probe, bounded output/artifact capture, timeout status, production-source integrity checks and state-matched same-trajectory replay. |
| `security_methodology.py` | Domain guidance for protocol comprehension, property/assumption modeling, independent investigation, appropriate local experiments and verification. |
| Existing property lab | Immutable source-linked property records, experimental plans/observations, trace relations, scope coverage, independent verification and evidence provenance. |
| Runtime and UI | Explicit local-tool permissions, PATH discovery, CLI/domain/policy selection, continuous allocation events, new session inspectors, throttled campaign output events. |
| Benchmark | Classic, Bayesian and hybrid policies selectable under shared infrastructure, in addition to existing direct/RSA/ODSA baselines. |

### Policy model and scientific limits

The experimental policy is a finite-horizon approximation with independent
conditional Bernoulli outcome families keyed by domain, operator and provider.
Its current objective is probability of at least one labelled success minus
normalized resource cost, not true vulnerability recall or task utility. It
uses explicit priors and per-family observed mean costs, not a trained simulator.
Unknown or unlabelled outcomes never count as successes or failures. Only
protected executable-oracle results for appropriate non-security tasks are
currently automatic labels. Open-ended security work remains unlabelled; the
hybrid policy therefore generally falls back to its diversity/attempt baseline.
No reliable transferable calibration or optimality claim is made. The
resource estimator is advisory; authoritative per-call reservations remain in
`Budget`. Lookahead is bounded to the proposed action frontier. The archive is
inspired by Quality-Diversity, not an implementation of full MAP-Elites with
learned descriptors. Structural identity is not logical equivalence, and no
semantic-entropy probability or LLM consensus is proof.

### Managed experiments

The specialist module exposes `experiment` with `op=catalog|list|run|replay`.
`run` accepts a tool adapter, argument array, relative working directory, optional
property record ID, declared artifact paths and timeout within `tools.timeout`.
For example, for a user-owned local Foundry fixture:

```json
{"tool":"foundry","arguments":["--match-test","testCounter"],"artifacts":[],"timeout":60}
```

Native primary calls use the `parameters` envelope for domain tools; structured
worker calls use direct `args`. The wrapper records command evidence, version
probe evidence, output, declared artifact hashes, state before/after, and status.
Foundry JSON and a single Z3 SAT/UNSAT/UNKNOWN response have conservative explicit
classification. Medusa, Echidna, Halmos, Slither, Wake, hevm, ItyFuzz and other
adapters execute their installed CLI with supplied arguments and retain raw
observations; they do not yet provide comprehensive version-specific parsers,
automatic corpus transfer/minimization or a generalized fuzzer scheduler.
A nonzero exit is not a confirmed vulnerability; exit zero is not proof. The
agent can still invoke arbitrary permitted local commands via the existing
shell and `run` tools. Managed replay is restricted to the same trajectory and
matching source/workspace and declared pre-execution artifact state. It does not
restore a prior corpus or recreate external state automatically. Long-running
experiments occupy a worker; there is no detached managed-job API yet.

### Program graph

The graph binds compiler input source content to immutable source hashes. It
exposes declarations, inheritance, syntactic state effects, call references,
control-branch hints, storage-layout rows and unknown effects. It does not
establish compiler provenance, feasible paths, dynamic dispatch, full aliasing,
interprocedural data flow or semantic completeness. Agent-proposed properties
and the existing source-linked evidence ledger remain necessary. Use actual
compiler artifacts where available, or record the absence explicitly.

## Local tool smoke check

`python scripts/v6_foundry_smoke.py` is a deliberately harmless, temporary,
self-contained Foundry project. It requires the user's installed `forge` and a
working compiler. It runs a managed local test and emits the actual result. It
is not an exploit, a detection benchmark, or a substitute for the project's
own tests. It does not change the user's audited repository or use a live RPC.
Use `aarsa --local-tools doctor` to inspect all installed executables. See each
installed tool's help/configuration for version-specific options.

## Outstanding work and release gate

The following elements of the proposed complete V6 specification are not fully
implemented: a unified primary/worker context compiler; native persistent PTY,
background job control and general-purpose MCP client; full semantic equivalence
or entailment, learned diversity/attractor models and cross-session calibrated
policy transfer; a sound, compiler-derived interprocedural protocol/data-flow
graph; specialized per-tool fuzzing/solver lifecycles, coverage interpretation,
portable corpus/seed reconstruction and automatic minimization; dedicated
user-facing external adjudication and general-domain outcome learning; full
policy-as-action ODSA integration and validated lookahead over real dependencies;
physical terminal performance and target-machine process/sandbox matrix.
The historical project-memory behavior is inherited, not a new curated public
security corpus. No real-model comparative or vulnerability-detection result
has been established, and no 10/10 or production-grade certification is claimed.

Keep the classic baseline available. Evaluate the new policy under identical
V6 infrastructure, using held-out tasks, independently adjudicated results and
measured resource costs before changing the default. Real installed tools and
model providers must be validated on the target Linux machine.
