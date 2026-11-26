# AARSA — Adaptive Agentic Recursive Self-Aggregation

**V13.0.1 — immutable support bundles and evidence-bound review.** V13 replaces model-authored finding state with a canonical append-only security ledger and deterministic host reducer. A hypothesis becomes reportable only when one exact lineage-visible support bundle binds its materialization, provenance-checked witness, compatible causal control, distinct-worker replay set, impact extension, bundle-owned evidence and independent adversarial assessment. Later unrelated experiments cannot churn an already reviewed bundle. Models can propose research and request bindings; they cannot write promotion state, controls, replay success, provenance, validation, reviews or findings directly.

The V13 semantic scheduler enforces configured call/token/cost phase portfolios with operator-aware admission leases, minority-reserve allocation, per-family plateau stopping, and bounded intent-to-EVM sequence search while retaining the existing controller. Content-addressed replay and finding bundles preserve exact portable harness artifacts without treating a historical harness checkout as the current verifier state. Optional interactive approvals pause before exact risky operations without consuming the research clock. See the [V13.0.1 release notes](docs/V13.0.1-RELEASE.md), [architecture](docs/V13-ARCHITECTURE.md), [security engine](docs/V13-SECURITY-ENGINE.md), [validation](docs/V13-VALIDATION.md), [migration](docs/V13-MIGRATION.md), and [example configuration](examples/v13-security.toml). These are engineering controls, not a claim of guaranteed discovery or benchmark superiority.

```sh
aarsa --workspace /path/to/authorized-project
# In the TUI: /audit Review the authorized protocol
# Then: /protocol, /hypotheses, /experiments, /semantics, /findings
# Optional: /permissions → interactive approvals; /approvals shows pending work
```

**V12.0.0 — local research correctness and evidence integrity.** See [V12 release notes](docs/V12-RELEASE.md) and [validation](docs/V12-VALIDATION.md). Graph revisions are explicit; unadjudicated output is not vulnerability evidence; exact-witness reductions fail closed; the terminal shows review outcomes, convergence and reserve inventory. V11 notes below are historical.
**V11.0.0 — deep semantic data-flow and execution-fed exploit synthesis.** V11 extends the non-symbolic interprocedural engine with field-sensitive storage paths, bounded alias classes, type-directed dispatch, dominance/post-dominance, control dependence, natural loops, Yul effects, bytecode control blocks, proxy-layout compatibility surfaces, exact arithmetic boundaries and generic state-machine obligations. It adds hard-bug investigation families for repeated precision drift, cached-derived-state divergence, incomplete composite identity, attacker-created counterparties, alternative settlement paths and round-trip value creation. Synthesized Foundry causal-control harnesses can now be compiled, executed, fed back into the diversity-preserving Pareto frontier and greedily minimized. These are architectural and regression-tested capabilities—not measured precision, recall or world-class performance claims. See the [V11 release notes](docs/V11-RELEASE.md) and [V11 validation](docs/V11-VALIDATION.md).

**V10.0.0 — interprocedural security data-flow and evidence-aware exploit-plan scaling.** V10 adds a bounded call/return-aware abstract data-flow engine over source-matched Solidity compiler ASTs, explicit unknown-effect reporting, source-to-sink witnesses, structured exploit-family synthesis, compatibility-gated RSA recombination, semantic lanes, Pareto admission and marginal-gain stopping. It deliberately does not use symbolic execution. Static flows and synthesized plans remain hypotheses until local execution, replay and paired controls support them; this release does not claim measured world-class detection. Start with the [V10 release notes](docs/V10-RELEASE.md) and [V10 validation](docs/V10-VALIDATION.md).

**V9.0.0 — semantic thesis framework.** V9 added compiler-bound security investigation surfaces, the `contextual_v9` semantic portfolio, source-linked finding candidates with mandatory paired positive/negative-control reproduction records, versioned policy state shared by backend and frontends, terminal `/semantics` and `/findings` inspectors, empirical-evidence readiness gates, and a real Solidity-toolchain CI smoke workflow. Existing RSA and V7/V8/V8.1 policies remain selectable controls. See the [V9 release notes](docs/V9-RELEASE.md), [V9 thesis protocol](docs/V9-THESIS-PROTOCOL.md), and [V9 validation](docs/V9-VALIDATION.md).

```sh
python -m pip install -e '.[dev]'
aarsa --config examples/v9-thesis.toml --workspace /path/to/authorized-project --policy contextual_v9 tui
# In the terminal: /audit ..., then /semantics, /findings, /compute and /jobs
```

`/semantics` shows deterministic compiler-bound investigation targets, never findings. `/findings` separates source-linked root-cause hypotheses from paired local reproductions. A paired reproduction remains candidate-generated evidence and still requires independent review. Run `python scripts/v9_real_toolchain_smoke.py --require forge solc slither --output toolchain.json` in the intended environment before collecting thesis results.

**V8.1.0 — reproducible research release.** AARSA includes a separate finite-horizon portfolio policy (`contextual_v81`), human-authored hash-sealed local study plans, a shared CLI/TUI study workflow, per-obligation evidence reporting, source-map and graph integrity checks, portable export verification and assigned-budget benchmark analysis. Existing RSA and V7/V8 policies remain selectable as controls. This is experimental software, not a certified autonomous auditor.

```sh
python -m pip install -e '.[dev]'
aarsa --demo --config examples/v81-study.toml --workspace examples/v81-study --study-plan examples/v81-study-plan.json study-check
aarsa --demo --config examples/v81-study.toml --workspace examples/v81-study --study-plan examples/v81-study-plan.json tui
```

In the terminal use `/study check`, `/study run`, `/study report`, and `/compute`. The demo is an offline fixture, not evidence of model performance. Read-only study mode still uses the configured inference provider unless `--demo` is supplied. Only submit authorized, approved source to that provider.

**V8.0.0 — Auditable research and evaluation.** AARSA retains the V7 contextual policy and classic RSA controls and adds the opt-in `contextual_v8` policy, conservative marginal evidence accounting, parent-independent revisit penalties, exact local trace relations, a provenance-linked review inventory and paired security benchmark reporting. It is experimental software for authorized local review, not a validated autonomous auditor. See [V8 release notes](docs/V8-RELEASE.md) and [V8 validation](docs/V8-VALIDATION.md). The historical [V7 release notes](docs/V7-RELEASE.md) remain available.

```sh
python -m pip install -e '.[dev]'
aarsa --version
aarsa --config examples/v8-local-review.toml --demo --workspace examples/v3-local run 'Review the local counter fixture' --output-format json
# After configuring your model and explicitly authorizing a local workspace:
aarsa --config examples/v8-local-review.toml --workspace /path/to/authorized-project run 'Review the local protocol documentation and source' --output-format json
aarsa inspect SESSION_ID review_v8
```

The V8 sample disables command execution, edits and web tools. It does not disable configured remote inference when used without `--demo`; only use a provider approved for the source you share. For reproducible controlled evaluation, run `aarsa benchmark MANIFEST --modes contextual contextual_v8 ...` with the global configuration flags before the subcommand. See V8 release notes for the distinctions between review evidence, tool output, model claims and independently adjudicated correctness.

### Use tools already installed on your Linux machine

```bash
# Run from your authorized project with your existing configured model.
aarsa --local-tools --domain security --policy contextual_v9 doctor
aarsa --local-tools --domain security --policy contextual_v9
```

Then use `/audit Review the authorized local project` (or ordinary chat for general tasks). `--local-tools` explicitly enables trusted, **unsandboxed** Bash and installed development executables; no binary is bundled or installed. The default remains command execution disabled. In `/permissions`, choose `interactive` approval to require allow-once / allow-session / deny for exact risky operations. For isolation, use `--auto` with specific allowed executable names and `tool_dirs` configured under `[tools]`. Trusted commands execute in candidate checkouts but can access the host; they are not a security boundary. Tool availability is not equivalent to a successful compile. The selected compiler, dependencies and caches must be usable in the execution environment. A local campaign's default timeout is 60 seconds; configure `[tools].timeout` and the session time budget for longer tests.

`/policy classic|bayesian|hybrid|contextual`, `/domain`, `/jobs`, `/compute`, `/archive`, `/coverage`, `/properties`, `/calibration`, `/tools`, `/permissions` expose the new and existing inspection surfaces. `--cartridge` remains a compatibility alias for `--domain`; `security` and `smart_contract_security` select the same module. The agent may use `run`, `bash`, `protocol_graph`, `research_record`, `property_check`, and `experiment` where permitted. Managed experiment adapters preserve tool observations and artifacts, not automatic proof or tool-specific complete semantic interpretation. A normal message still uses the unified primary agent and need not spawn a population. See the [V7 notes](docs/V7-RELEASE.md) and the [V6.1 interface reference](docs/V6.1-RELEASE.md) for configuration, limits and local testing.

## Install on Linux

Python 3.11+ is required. The current implementation targets Linux (POSIX locks, process groups and optional Bubblewrap isolation).

```bash
cd aarsa
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
aarsa --demo --workspace examples doctor
aarsa --demo --workspace examples run 'Inspect these files' --mode direct
pytest -q
```

For use from any directory, install globally in your own user environment with `pipx install '.[pdf]'` from the project directory (or `pipx install .` without PDF extraction), or `uv tool install .`. On Debian, install `python3-venv` if needed. The demo is a deterministic integration fixture, not a real reasoning model. The default full-screen prompt_toolkit interface is installed with the core package. `aarsa textual` is now a compatibility alias for the maintained prompt_toolkit frontend. `aarsa chat` is a simpler inline Rich alternative. The old optional Textual source remains for compatibility/testing, not as a second maintained CLI frontend.

## Connect your own LLM (custom provider)

Use `openai` for any compatible Chat Completions gateway, including private HTTPS gateways and loopback inference servers. The URL is the API root, not the complete `/chat/completions` URL. Use the provider's exact model ID. No OpenAI account is required for compatible non-OpenAI endpoints.

```bash
# One-shot interactive setup: hidden key prompt; no key in argv or config.
aarsa --provider openai \
  --base-url https://YOUR-GATEWAY/v1 \
  --model YOUR-MODEL-ID \
  --key-env AARSA_API_KEY --prompt-api-key
```

For persistent nonsecret configuration, copy `examples/custom-provider.toml` to `~/.config/aarsa/config.toml` (or select a trusted file with `--config PATH`; project-local configuration is no longer implicitly loaded). Set the actual API key before launching:

```bash
read -rsp 'API key: ' AARSA_API_KEY; echo
export AARSA_API_KEY
cd ~/projects/your-project
aarsa doctor
aarsa
```

```toml
[provider]
kind = "openai"
base_url = "https://YOUR-GATEWAY/v1"
model = "YOUR-MODEL-ID"
key_env = "AARSA_API_KEY"
# reasoning_effort = "high"  # only if the endpoint supports it
# token_field = "max_tokens" # overrides automatic token-field selection
```

Configuration precedence: command-line flags > `AARSA_PROVIDER`, `AARSA_BASE_URL`, `AARSA_MODEL`, `AARSA_KEY_ENV`, `AARSA_REASONING_EFFORT`, `AARSA_TOKEN_FIELD` > TOML > defaults. `--config PATH` or `AARSA_CONFIG` chooses the file; otherwise only the user configuration is automatically loaded; a repository configuration must be explicitly selected and trusted. CLI flags are global and must precede the subcommand. `--prompt-api-key` also works with `resume` and reads the saved session's primary key environment variable name. Use different environment variables for optional `[scout_provider]` and `[verifier_provider]` settings. No key is included in config or request/response audit metadata by design. Never paste keys into chat, prompts, source files, URL query strings or slash commands. Prompts and repository evidence are sent to the configured model endpoint.

| API kind | Endpoint relative to base URL | Authentication |
|---|---|---|
| `openai` | `/chat/completions` | Bearer key, optional for unauthenticated local servers |
| `responses` | `/responses` | Bearer key |
| `anthropic` | `/messages` | `x-api-key`, native Messages API |
| `local_prefix` | `/completions` | Optional Bearer key; experimental, loopback only |
| `codex`, `opencode` | Installed external CLI | Its own login/configuration; trusted opt-in |
| `demo` | None | Offline fixture |

Only HTTPS and loopback HTTP are allowed. For API gateways that accept reasoning effort with `max_tokens`, set `token_field = "max_tokens"`; for providers requiring `max_completion_tokens`, select that explicitly. Omit unsupported reasoning effort or temperature. APIs with incompatible schemas require a custom adapter. The external CLI adapters are text-generation transports (the harness runs its own tools), not wrappers that provide exact control over a third-party agent's internal reasoning context. They are explicitly trusted because they can access host resources and credentials. Their internal token/cost consumption cannot be strictly capped. Provider usage is reported when present; otherwise reservations remain estimated.

## Operate the terminal agent

### Start from anywhere

```bash
cd ~
aarsa
```

There is no need to make a throwaway workspace to say hello. In a project, the terminal discovers the nearest recognized project root. From home or an unrecognized directory it starts without an authorized project. Select one with `/workspace` or `/workspace ~/projects/my-project`. Explicit `--workspace PATH` is also supported. The home directory and its ancestors, system roots and unsafe session/workspace overlaps are rejected; nested AARSA state storage is specifically excluded from authorized snapshots. Select a narrow project and review its contents before transmitting evidence to a model provider.

Ordinary messages now use the unified primary agent, with model-callable tools instead of a regex-selected tool-free chat lane. A greeting can finish in one call; public documentation can be fetched without a project. An explicit request to read supplied URLs triggers bounded retrieval before inference, with failures and references shown in the conversation. Local inspection lazily creates a checkout when necessary. Model-directed research handoff is exposed in an authorized project unless direct mode is selected; the model is instructed to use it only for explicitly requested substantial local research. `/audit` and `/investigate` remain reliable explicit research entry points. `/mode deep`, `/mode extreme`, `/rsa` and `/continue` retain the existing research controls. Headless `ask` uses the unified primary runtime; headless `run` retains the configured research strategy. See the V5.2 guide for current capability limits. Paused primary tasks can be extended using `/continue ADD_CALLS ADD_TOKENS ADD_SECONDS`. Follow-up unified tasks restore linked isolated edits when the baseline is compatible; conflicts block rather than overwrite host changes.

### The maintained terminal interface

The conversation-first terminal remains the maintained frontend. Historical screenshots in `docs/` are retained as archival illustrations, not screenshots of V7.

The idle layout is conversation-first. A compact live status appears during a run; F3 or `/dashboard` toggles the expanded RSA panel. The panel reports actual committed events, not fabricated progress. F2 opens the worker inspector; Ctrl+G opens selected-worker genealogy, with real parent and child IDs. Hypothesis/evidence counts are recorded candidate reports, not proof of correctness or globally deduplicated claims. The context meter is an estimate, not a provider's authoritative context usage.

Model work, snapshots, tools and ranking run on a separate engine loop. Committed event batches are read off the UI loop; no periodic database reads while idle. The bounded transcript supports scroll-follow, searching and older pages, Markdown styling and fenced-code highlighting. It is not a full Markdown layout engine or an unlimited virtualized transcript. Public model output from supported chat APIs is streamed over SSE; incomplete/cancelled responses remain partial. Workers retain structured completions; live worker activity, tools, verification, and controller events are shown in the conversation, and the main chat automatically displays the selected result or partial findings with stopping reason. No simulated token-by-token effect. For gateways that explicitly reject streaming, AARSA can retry once in completed-response mode within the budget. You can also set `streaming = false` in `[provider]`.

Type `/` for immediate command suggestions, Ctrl+P for the searchable palette, and Tab to complete a selected suggestion. `@` completes relative project paths; it is a text reference, not automatic file upload. `$skill-name` selects a locally installed skill for the next investigation only. Use `/skills` for longer-lived selection. Alt+Enter inserts a newline; `/editor` or F7 opens an external editor. Ordinary messages typed during an active run queue as follow-ups. Use `/steer TEXT` to explicitly steer subsequent worker turns; this does not manipulate in-flight reasoning tokens. Backspace deletes text normally (both terminal encodings); F1 opens help. Esc closes any modal or dismisses the command menu and returns focus to the conversation composer. Ctrl+C requests cancellation and clears queued prompts. Ctrl+Q exits safely.

### Provider profiles

Use `/provider` or Ctrl+O to enter **Base URL, Model ID, API key**. Saving the three-field OpenAI-compatible form stores non-secret profile settings locally (0600 permissions); the key is process-only by default. A blank key retains an existing key only for the same endpoint or allows keyless loopback inference. `/providers` lists profiles, `/providers test` asks confirmation before a small live completion, `/providers tools` asks confirmation for a separate native-function compatibility probe, and `/model` attempts optional model discovery. Manual model entry always works. Saving a profile does not contact the API or certify connectivity. On restart, the saved profile is restored if no explicit model config takes precedence. Supply the key again via `/provider` or `aarsa --prompt-api-key`. Optional `/providers remember` uses an explicitly approved, supported OS keyring (install `pipx install --force '.[credentials]'` from the project). There is no plaintext fallback; actual OS keyring availability depends on your environment. Advanced provider settings remain in CLI/TOML.

### Commands and shortcuts

| Command / key | Behavior |
|---|---|
| `/help`, F1, Ctrl+P | Searchable command palette |
| `/provider`, Ctrl+O; `/providers` | Three-field setup; saved profiles and diagnostics |
| `/model [MODEL]`, `/effort LEVEL` | Discovery/manual model selection and effort |
| `/workspace [PATH]` | Select an authorized project for future tasks |
| `/chat MESSAGE`, `/agent MESSAGE`, `/investigate MESSAGE` | Unified primary chat, explicit single agent, explicit investigation |
| `/mode MODE`, `/rsa N K T [BLIND]`, `/budget CALLS TOKENS SECONDS` | Compute controls |
| `/continue [CALLS TOKENS SECONDS]` | Explicitly extend the saved investigation allowance |
| `/tools [NAME ...]` | Locate installed executable paths, no execution |
| `/web-config brave`, `/web-config searxng URL`, `/web QUERY` | Configure and query an optional search service |
| `/fetch URL` | Retrieve public document text (no search key needed) |
| `/bash COMMAND`, `!COMMAND` | Explicitly permitted Bash command in a disposable checkout |
| `/dashboard`, F3; `/activity` | Expanded/compact dashboard and activity timeline |
| `/agents`, F2; `/genealogy`, Ctrl+G | Searchable worker and lineage inspectors |
| `/hypotheses`, `/evidence [ID]`, Ctrl+E; `/verification` | Inspect structured findings and evidence |
| `/stats`, `/status`, `/result`, `/diff [ID]` | Compute and selected result/diff |
| `/apply [ID]` | Review changes, confirm and check original baseline before applying |
| `/steer TEXT`, `/queue`, `/queue clear`, `/stop` | Explicit steering, queued tasks and cancellation |
| `/skills`, Ctrl+S | Skill discovery and picker |
| `/skills remember` | Save enabled skills for the selected project |
| `/permissions` | Review next-task permissions and configured/interactive approval mode |
| `/approvals`, `/approve ID [once/session]`, `/deny ID` | Inspect and resolve paused risky operations |
| `/sessions [QUERY]`, `/resume SESSION`, `/branch INSTRUCTION`, `/new` | Saved work, recovery, branching and fresh conversation |
| `/export PATH` | Export current session (contains private project data) |
| `/search [TEXT]`, Ctrl+F; `/history` | Find displayed text and inspect older retained pages |
| `/theme [dark/light/native]` | Persist theme preference |
| `/editor`, F7; `/doctor` | External editor and local diagnostics |

Session settings are immutable for a checkpoint; provider, project, permission and skill changes apply to new tasks. Configured permissions are always the hard outer boundary. Interactive approval, when enabled, adds an exact-action prompt but can never elevate that boundary. Command execution remains disabled by default. Applying candidate changes to the original project always requires explicit confirmation in the TUI. For rollback use version control. Use `/sessions` to reopen saved tasks/results and resume unfinished work. UI preferences are stored in `ui.json` under AARSA state, including supported shortcut overrides (for example `{"theme":"dark","keys":{"palette":"f6"}}`). Cancellation and quit bindings are reserved.

See [palette preview](docs/palette.png) and [expanded offline investigation](docs/investigation.png). The images are rendered from actual prompt_toolkit terminal screen cells using the offline fixture; they are not live paid-model results.

## Local Agent Skills

AARSA discovers standard `SKILL.md` packages automatically under `~/.agents/`, including `~/.agents/skills/`. Installed packages linked by a directory symlink are also supported. Discovery reads metadata only; it does not enable every skill or load every instruction into the model. In the default UI use `/skills` (or Ctrl+S), type a search term, navigate with Up/Down, press Enter to enable/disable, and Esc to return. F4 previews selected skill instructions; F5 refreshes discovery. `/skills use solidity-auditor` or `/skills solidity-auditor` enables that skill by unique ID/name; subsequent natural-language tasks use it. Multiple skills can be enabled. `/skills clear` resets the selection. Changes apply to the next task; stop the current run before changing enabled skills. `/skills remember` persists the selection for the current project. To configure general defaults:

```toml
[skills]
roots = ["~/.agents"]
active = ["my-skill"] # exact installed ID or unique name; default []
```

Headless commands:

```bash
aarsa skills
aarsa skills solidity
aarsa --skill my-skill run 'Perform the authorized task'
aarsa inspect SESSION skills
```

At session creation selected instructions and bounded UTF-8 text resources are pinned as content-addressed artifacts, separate from the target workspace. The worker receives the exact `SKILL.md` text as user-authorized guidance, subject to the normal context budget; it can use `skill_list` and `skill_read` to fetch references/scripts from the pinned package. Resuming a session uses the saved snapshot, not changed local files. Branching preserves the original snapshot unless the selected configuration changes. The skill system does not import or execute installed scripts, enable shell access, elevate permissions, or automatically install dependencies. Scripts can be read and explicitly staged/executed through the ordinary authorized workspace tools when permitted. Non-text resources, hidden paths, common credential filenames and internal symlink resources are excluded; the system is not a secret scanner. Discovery and resource snapshot limits fail explicitly or show warnings. Active skill text and accessed resources may be sent to the selected provider and stored in session exports; activate only packages you trust. A skill requiring a proprietary external agent runtime may need adaptation.

## Headless execution

```bash
aarsa run 'Investigate this repository' --mode deep --output-format json --non-interactive
aarsa sessions
aarsa inspect SESSION genealogy
aarsa inspect SESSION evidence
aarsa inspect SESSION candidate CANDIDATE_ID
aarsa inspect SESSION diff
aarsa resume SESSION
aarsa branch SESSION 'Explore a different approach'
aarsa export SESSION investigation.zip
aarsa apply SESSION # review diff, then explicitly confirm
```

`aarsa apply` changes the original workspace only after explicit confirmation (or `--yes`) and baseline hash/mode preflight checks. A selected candidate's files are not automatically applied; follow-up tasks use the original workspace unless you explicitly apply changes. `apply` is not a transactional filesystem snapshot: do not edit the target concurrently; use version control for rollback. Export archives contain source snapshots, full public model responses, prompts and evidence; handle them as private project data.

## How the engine actually works

1. Snapshot the authorized workspace to immutable content-addressed artifacts. Each worker gets a separate checkout, tool permission set and budgeted model turns.
2. Generate N independent initial investigations, each with its own structured hypotheses, evidence, rejected hypotheses, open questions and optional patch.
3. For every subsequent generation sample K distinct candidates from the previous generation per non-blind child; actual K is reduced only if too few viable parents exist. Parents are recombined by the LLM, not concatenated into one global summary. Blind workers receive no current-run parent/archives/reviews. All candidates and genealogy are recorded.
4. Reconstruct a bounded context using parent packets and evidence references. Full artifacts stay retrievable by ID. Compact and deduplicate observations first, prioritize relevant exact excerpts, inject compact parent cards and only expand within the configured ceiling when necessary. Explicit context-length rejection can trigger one smaller-context retry where reconstructable. Context budgets default to conservative byte estimates; optional calibrated estimation and explicit `tokenizer = "tiktoken:cl100k_base"` or another matching encoding is supported with `aarsa[tokenizers]`. Configure `context_window` when known. Estimates are not a provider billing guarantee.
5. Scouts route direct searches through deterministic tools, simple queries through one independent scout, and difficult queries through three. Scouts operate read-only; evidence is returned with provenance, not just assertions.
6. If a worker finishes with unresolved assumptions, allocate a checkpoint refinement turn (when budget permits). The optional `local_prefix` transport uses visible-prefix continuation on a compatible local completion server; no manipulation of opaque hosted reasoning tokens. User steering changes future model turns, not in-flight token generation.
7. Gate known-invalid candidates before inheritance or selection; verify evidence applicability to reconstructed candidate state, pin configured oracle inputs, and protect a final-selection budget. Screen the eligible population using round-robin comparisons, tournaments or grouped screening as the remaining budget permits. Record uncovered candidates and provisional selection rather than implying universal judgment. Independent reviewers can request bounded investigative tools. Review-supported claims are not proofs.
8. Adapt population width and per-worker resource plans using independently assessed claim-level observations, weak exploratory novelty, answer comparison, unresolved targets, observed compute efficiency and remaining budget. Some children investigate promising unresolved hypotheses while others retain independent exploration. Stop on generation ceiling, budget exhaustion, stagnation or a user-designated decisive oracle. Diversity and progress metrics remain heuristic. Preserve the selected answer by default; optional final synthesis is budgeted and leaves patch selection unchanged.

All model requests (including scouts, reviews, prefix continuations and synthesis) reserve from one ledger before execution. Concurrent slots cannot independently overspend the configured reservation ceiling. Provider-specific usage, hidden reasoning and unexpected overruns can exceed estimates; cancellation does not guarantee the remote provider stops billing. Time and cost of unreported external CLI work are not enforceable by this harness. Completed workers are durable individually; on resume, completed rollouts in the interrupted generation are recovered, while unfinished work can restart. Strict generation checkpoints remain the default. An experimental fixed-width pipelined schedule is opt-in. No private hidden reasoning traces are requested or reconstructed.

## Tool security and verification

Default configuration is read-only relative to the original workspace, with writes enabled only in isolated copies. Commands are disabled. Opt in to Linux Bubblewrap (install `bubblewrap` and ensure your kernel permits namespaces) and explicitly allow commands:

```toml
[tools]
execution = "bubblewrap"
allowed_commands = ["python3", "forge"]
allow_edits = true
[verify]
checks = [["python3", "-m", "pytest", "-q"]]
```

This example assumes executables are in mounted system directories and required dependencies are available inside the sandbox. Bubblewrap has no network or host home mounted. Sandbox unavailability fails closed. For a Foundry installation outside system directories, add the specific installation directory (for example `~/.foundry/bin`) to `[tools].tool_dirs` or the permission form. Only explicitly authorized directories are mounted read-only; required dependencies must be available. Never mount your whole home directory. Allowing Bash grants access to shell subcommands within the chosen execution boundary; the executable allowlist is not a subcommand filter. `trusted` execution runs commands on the host, not in a security sandbox. Use only with code you trust; a command allowlist alone is not a sandbox. Trusted external CLIs and installed cartridge tools run outside the Bubblewrap command sandbox. Linux process-group cancellation is tested for ordinary descendants, not a hostile process that deliberately escapes its group; the isolated mode adds PID namespaces.

Workspace snapshots exclude symlinks, configured ignore paths, `.git`, `.env*`, common private key patterns and other standard development directories. This is not a DLP scanner. Inspect and restrict the workspace before sending source or proprietary information to a provider. Network access via model providers is intentional; command execution is separate. SQLite sessions are local, content-addressed and private by default. Model-proposed evidence IDs are checked for membership; citation integrity and a passing test do not guarantee a claim is true. Use explicit independent tests for consequential decisions.

## Strategies and benchmarking

`direct`: one tool-capable agent; `best_of`: independent rollouts only; `sequential`: one candidate per generation; `rsa`: unaugmented random K-subset recombination without blind workers/archive/scouts/interventions; `adaptive`: configurable full harness. `balanced`, `deep`, `extreme` select increasingly expensive starting presets. `odsa` is an experimental bounded action scheduler inspired by discovery/comparison/acceptance research, not a paper reproduction or benchmark claim. See `examples/custom-provider.toml` for the full configuration.

Benchmark runner accepts a JSON manifest of tasks, each with its own workspace and withheld grader directory (the grader is copied only **after** candidate selection):

```json
{"tasks":[{"id":"example","workspace":"work","prompt":"Fix the behavior","grader":{"directory":"oracle","argv":["python3","{grader}/grade.py","{workspace}"]}}]}
```

Paths are relative to the manifest. `public_checks` is optional, separate from the grader. Use Bubblewrap and put grader/workspace in separate directory trees. Trusted mode does not prevent malicious host reads. Grade programs must return exit 0 for a correct result. Grade time is separately reported. Example:

```bash
aarsa benchmark tasks.json --modes direct best_of sequential rsa adaptive no_archive no_scouts no_interventions no_diversity fixed_compute no_review --repeats 3 --budget-scales 0.5 1 2 --output results.json
```

Each budget tier shares maximum inference ceilings and paired seeds, not necessarily identical realized compute. Reports include realized calls, tokens, estimated cost, pass rate, per-task results and descriptive pairs within 10% realized reported token usage. New text-only baselines and shared-selection variants are described in the V2 release notes. A proper scientific compute-matched study needs many unseen tasks, budget sweeps, repeat seeds and analysis at matched realized costs; the runner does not certify model training-data contamination or superiority. The fixture tests exercise the benchmark workflow, not real-world intelligence.

## Architecture and extension

`src/aarsa/` contains engine, population, budget, agent, context, providers, process, workspace, tools, verification, session, store, cartridges, benchmark, chat and TUI modules. The headless CLI and interactive frontends share the same engine/session controller and typed Pydantic state. `cartridges.py` defines built-in general, coding, security, math and research cartridges, and a trusted installed plugin interface via `aarsa.cartridges` entry points. Custom plugins return a `Cartridge` with guidance, verification rules and optional async `DomainTool`s; tools must be explicitly enabled by name in configuration. Built-ins are intentionally modest and not full specialist audit or theorem-proving toolchains. The `math` cartridge includes an exact rational tool (enable `rational` in `tools.enabled_cartridge_tools`).

State lives in `~/.local/state/aarsa` unless overridden with `AARSA_HOME` or `--home`. It contains one SQLite database and content-addressed artifact directory per session. Events expose budget accounting, worker genealogy, scout calls, intervention events, verification and controller decisions. `aarsa inspect SESSION events` is the structured observability interface; no OpenTelemetry exporter is bundled.

## Release validation and limitations

V4 is a working upgrade with local regression coverage, not a production-certified or scientifically proven world-class system. Offline and mocked provider tests cover core behavior, including budgets, recursion, state injection, workspace controls, verification, benchmarking, session controls, subprocess cancellation, the default terminal frontend, and local skill activation. No live paid provider run or real benchmark comparison has been performed in the build environment. The default prompt_toolkit UI is exercised with keyboard input and a live offline engine; the optional legacy Textual module remains skipped (the maintained prompt_toolkit frontend is tested). Interactive hardware/terminal-specific speed and behavior still need real-machine validation. Optional tiktoken installation is not tested in this environment. Bubblewrap needs validation on the target kernel. API and external CLI versions vary; the adapters have not been live-tested against every endpoint. True model-server decoding intervention requires compatible inference access; no universal mid-token steering or private reasoning access is promised. The `local_prefix` backend is experimental visible continuation, not a claim of exact reproduction of s1 or of hidden reasoning injection. No provider-specific performance guarantees, universal correctness, zero false positives or zero context degradation are claimed.
