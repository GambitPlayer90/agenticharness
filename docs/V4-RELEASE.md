# AARSA 4.0.0 — Project Research

V4 extends the V3 source directly. It retains the existing AARSA terminal, provider profiles, skill loading, inference budgets, RSA, ODSA-inspired schedule, evidence storage and verification. The security cartridge is a first-class option, not a replacement for normal chat. The emphasis is authorized local source review, traceable observations and transparent limitations.

## Install and start

Python 3.11+ on Linux. From the extracted `aarsa` directory:

```sh
pipx install --force .
aarsa --version
```

Back up the existing AARSA state before upgrading. Existing V3 session/config fields are accepted; V4 adds optional security settings and new metadata. Older exports remain readable, but downgrading is not guaranteed. The provider key remains process-only or in the explicitly selected credential store. The source of the release is the uploaded V3 archive, not Prime Agent.

From a trusted, authorized local project:

```sh
aarsa --cartridge security --workspace "$PWD"
# If the authorized source reporting scope is src/, for example:
aarsa --cartridge security --workspace "$PWD" --review-scope src
```

Use `/provider` for the URL, exact model ID and key, `/skills` to choose installed instructions, `/tools` to discover local executables, and `/permissions` to view the existing explicit execution policy. Commands remain disabled by default. Trusted execution is not a sandbox. Bubblewrap requires target-machine testing, installed compiler/dependency tooling, and appropriate explicitly configured read-only tool directories. Do not enable trusted shell execution merely to make a compiler work. No live transaction execution is introduced by V4.

Example interactions in the TUI:

- `Hi, are you ready to review this project?` — ordinary discussion; no population.
- `/agent Explain the structure of this repository.` — ordinary single-agent work.
- `/audit Review the authorized local source and document observed properties, unsupported assumptions and remaining uncertainty.` — security cartridge, explicit review intent, pinned scope, evidence-aware reporting. With automatic adaptive mode, begins primary-first; manual modes retain explicit population choices.
- `/research` — cached source index summary (available after a query).
- `/continue 40 400000 600` — extend the previous local compute allowance explicitly, preserving committed work.

Normal chat remains available through `/chat`. Explicit `/investigate`, `/mode deep`, `/mode extreme`, `/rsa`, and `/mode odsa` retain their existing behavior. They may cost substantially more. Headless `run` retains the configured research strategy rather than silently switching presets. The optional legacy Textual code remains unmaintained; the maintained default terminal is prompt_toolkit.

## Explicit review scope

The trusted user config may specify:

```toml
cartridge = "security"
[security]
review_scope = ["src", "contracts/Counter.sol"]
full_review = false
```

Each scope entry is an exact workspace-relative path or directory, not a glob. Every selector must match a pinned Solidity, Vyper or Yul file, or the session refuses to start. Empty scope selects all pinned files with these extensions. Use repeatable `--review-scope` flags for invocation-specific selection. This is a coverage/reporting selection, **not an access-control boundary or evidence of bounty eligibility**. The original workspace permission policy controls tool access. `/audit` enables `full_review` for that invocation without changing saved configuration. A regular security task with explicit review language also uses the completion gate.

## Source-aware snapshots

Recognized Foundry and Hardhat project output directories are excluded from checkout and replay manifests when the automatic policy is selected. If a generated-named directory contains recognized source files, it is not silently excluded. Build-info JSON under recognized output roots is separately captured by content hash within independent configurable bounds. This avoids the V3 failure in which a large compiler artifact blocked source inspection. Source-matched AST artifacts are still untrusted repository data; they do not establish that a trusted compiler executed.

```toml
[tools]
generated_policy = "auto" # use "keep" to retain the old manifest behavior
max_build_info_bytes = 32000000
max_build_info_total = 64000000
```

Automatic handling covers common standard output layouts, not every custom build configuration. Large source trees, custom outputs, binary dependencies, ignored paths and symlinks retain existing snapshot limits and explicit exclusions. Snapshot and replay hashes exclude generated paths; rebuild generated outputs for each authorized tool experiment. Build-info capture has count/byte limits and warnings. It is not an authenticated build system.

## RLM-inspired structured research environment

The `security` and `solidity` cartridges expose the bounded, read-only `research_query` tool over the pinned baseline. There is no arbitrary Python execution, unrestricted recursion or extra network authority in this layer. Each response labels its source snapshot, limitations and pagination. Exact source must still be inspected via `read` and `artifact`.

| Operation | Meaning |
|---|---|
| `overview`, `files`, `symbols` | Pinned Solidity source inventory and declaration hints |
| `scope` | Pinned review paths and exclusions |
| `components` | Contract/interface/library declarations |
| `entrypoints` | AST visibility metadata, or explicit unknown-visibility navigation hints |
| `state` | State declarations from source-matched AST data |
| `references`, `neighborhood` | Syntactic references and declaration ownership; not sound runtime call/dataflow edges |
| `coverage` | Deduplicated exact baseline line spans and AST declaration range observations |
| `claims`, `observations`, `experiments` | Authorized current trajectory records |
| `history`, `historical_claims` | Bounded conversation-linked same-project historical navigation |

`path`, `query`, `symbol`, `offset`, `limit` narrow results. Exact old evidence identifiers can be retrieved through `artifact` only if authorized by the linked project catalog. Historical retrieval validates the prior slice and provenance, stores a new local historical observation, and marks the original ID and session. It never counts as current source observation. Claims referring to historical data must be rechecked against the current source. Blind workers cannot use the history catalog or read ungranted evidence IDs. The catalog follows up to 16 linked sessions with bounded records, not every session on disk. It does not automatically resurrect prior command outputs, oracles, or tool permissions. Opening a different project clears the conversation-linked history in the maintained TUI.

## Completion and compute

A worker returning a final audit answer without any valid in-scope pinned source read is marked incomplete, and receives bounded corrective feedback if its budget permits. The final result includes physical source span coverage, not a claim of semantic coverage. Partial source coverage and missing independent review cannot justify automatic early acceptance in the progressive path. The controller can still stop for a generation, token, time or call limit; no local budget is a guarantee that all relevant code was understood. Even complete physical source coverage is not evidence of absence of vulnerabilities. An empty or out-of-range read is not a valid observation. Overlapping spans do not inflate the number of lines. Historical and edited-file observations do not count towards baseline coverage.

A conservative lazy primary lane handles some ambiguous security follow-ups: one model response can answer directly or request a bounded read-only local inspection. No snapshot is made for a direct answer. The host strips command, write, external search, auxiliary provider and population authority for the lazy lane. Inspection uses the original user task and authorized project. Ordinary factual/chat questions retain the conversational path, including SSE where supported. This is not a complete universal model-directed tool router or a full native RLM. Explicit commands are still the reliable override for hard or unusual tasks.

## Operational boundaries

V4 retains V3's RSA and verification algorithms. It does not implement a full compiler-authenticated semantic call graph, storage dataflow engine, proxy resolver, native isolated Python REPL, protocol-wide verified invariant database, specialist tool adapters for every fuzzer or analyzer, or a new vulnerability-detection algorithm. Existing tool execution and evidence recording are available with explicit permissions; actual installed Foundry/Slither/Wake/etc. behavior is not verified in the build environment. Scope accounting and local observations are not a guarantee of bug recall, absence, severity, or production impact. No real-model or compute-matched vulnerability-detection benchmark has been run for this release. Evaluate on authorized blind benchmarks with independent graders and matched model/compute before claiming research superiority. See `VALIDATION.md` for actual test results.
