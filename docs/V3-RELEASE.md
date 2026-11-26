# AARSA 3.0.0 — Security Research Harness

AARSA remains a general-purpose conversational terminal agent. V3 builds on the V2.1 source rather than replacing its interface or inference runtime. Its optional security cartridge adds a persistent, bounded local research environment for authorized source review and independently reproducible validation. It does not establish that an issue is exploitable in production or bounty-eligible.

## Install and migrate

Python 3.11+ is required. From the extracted `aarsa` directory:

```sh
pipx install --force .
aarsa --version
```

Existing settings, saved provider profiles, and sessions are retained. Back up your state home before upgrading: new conversation journals and capability metadata are added alongside session databases. Old histories remain readable; portable exports materialize history. Downgrading is not guaranteed to read the new journal format.

**Configuration trust change:** the current directory's `aarsa.toml` is no longer loaded automatically. Use `~/.config/aarsa/config.toml` or explicitly select a trusted file with `--config PATH` (or `AARSA_CONFIG`). Never trust a configuration merely because it came with a repository. Explicit config remains user-authorized configuration. The default execution policy is disabled.

## Everyday operation

Launch `aarsa`, use `/provider` to set your own model, `/workspace PATH` to select an authorized project, `/cartridge security` (or `solidity`) to activate the research tools, and `/skills` to activate local instructions. `/tools` performs non-executing tool discovery. Use `/permissions` to inspect or configure permissions for future tasks. With real tools, prefer a validated external sandbox or the Bubblewrap policy, and keep network access disabled for local checks. Trusted execution is not sandboxing.

- Ordinary conversation is still a lightweight path with no snapshot. User-authored prior requests can be recovered from a confirmation follow-up; assistant proposals alone are not treated as authorization.
- `/agent` selects the single-agent lane; a plain affirmative difficult request in automatic adaptive mode starts a primary attempt. The model can request additional computation with a concrete unresolved question, but the host controls budget and escalation. A complete answer without a remaining frontier can finish after the first candidate. No convergence or model confidence certifies safety.
- When justified, the next stage launches independent investigations; later stages can recombine eligible distinct parents using existing RSA mechanisms. Exact equivalent answer-only candidates are deduplicated. Distinct evidence, hypotheses and patches are not discarded by that rule.
- Explicit `/investigate`, manual `/rsa`, and deep/extreme presets retain population-first strategies. `/mode odsa` retains the existing bounded action-driven strategy. Headless benchmark modes retain their explicit compute controls. AARSA does not automatically invoke ODSA on every conversation turn.
- `/continue` preserves the existing explicit budget-extension workflow; auxiliary calls, provider errors and local limits remain visible. Backspace, Esc, and conversation-first output are retained.

## Research environment

The `security` / `solidity` cartridge exposes `research_query`. It has no filesystem-write, network, shell or recursive inference authority. It indexes the session's immutable baseline, with the artifact stored by SHA-256 and reused on later queries to that snapshot. It does not require an AST producer for basic navigation.

| Operation | Output |
|---|---|
| `overview` | Solidity files, symbols, AST references and limits |
| `files` | Paged paths, digests and source sizes |
| `symbols` | Paged declaration index with exact source locations |
| `references` | Paged syntactic declaration-reference edges from accepted build-info |
| `claims` | Current trajectory's hypotheses, not verified results |
| `observations` | Authorized evidence references for the current trajectory |
| `experiments` | Existing command-result references for the current trajectory |
| `coverage` | Baseline files with observed exact reads; not completeness or proof |

Use `query`, `path`, `symbol`, `offset`, and `limit` filters as appropriate. Default pages contain at most eight rows; large responses are reduced. The normal `read`/`artifact` tools retrieve exact material. The index is intentionally a navigation aid, not positive verification evidence. Source changes require rereading the actual candidate checkout. Blind workers cannot retrieve other workers' private observations through the research query.

Standard JSON build-info under a `build-info` directory is used only where embedded source content matches the pinned source bytes. It is still untrusted repository data, not authenticated compiler output. If absent, oversized, incompatible or stale, lexical navigation is available instead. The source reference graph is not a sound runtime call graph, storage dataflow analysis, proxy resolution, or invariant proof. The snapshot size limits apply to build-info; an oversized workspace may need narrower scope or explicit limits.

The existing tool runner, allowlists, source provenance, protected oracles, independent reviewer and cross-population discovery report are retained. V3 does not ship new specialist binaries or claim automatic compiler integration for every tool. Tools must be installed and explicitly permitted separately. Tests and any experiments should use authorized isolated local environments; no live-chain execution or fund movement is provided by the research layer.

`/research` shows the current session's cached index summary after a worker has used it. `aarsa inspect SESSION research` works on saved sessions. Full index data remains available as an artifact. The index is per pinned session; it is not an automatically refreshed global protocol database.

## Context and provider behavior

- Mandatory active skills are preserved by default (`[context] skill_loading = "strict"`). The configured maximum envelope is retained for skills. If it cannot fit, the run reports the required-context failure rather than retrying the same impossible compilation repeatedly. `[context] skill_loading = "paged"` is an explicit opt-in for a compact outline and retrievable original instructions; it does not guarantee the model reads every page.
- Provider/model capability records retain optional calibrated token estimates and observed working-context hints across sessions. Actual context capacity is not inferred with certainty. The default estimator remains conservative; use an explicitly supported tokenizer where available.
- Process-wide endpoint gates share request history, concurrency, cooldowns and optional `tokens_per_minute` reservations across sessions in the same process. No cross-process rate limit is promised. Reservations are conservative and not a billing oracle.
- OpenAI-compatible SSE requests ask for usage by default (`stream_usage = true`) and retry without the option if it is explicitly unsupported. Streaming rejection can still use the V2.1 fallback. Unknown usage remains reserved/estimated rather than fabricated.
- A hash-linked shared conversation journal stores common message prefixes once; exports retain a portable history. Context selection remains bounded and heuristic, not full semantic long-term memory. Journal reads still walk earlier messages.
- `--demo` clears live providers (including worker, focused and fallback routes), disables configured web/commands/oracles and selects only built-in cartridges. It is a deterministic fixture and does not simulate actual reasoning. It is not an OS network sandbox for arbitrary installed Python code.

## Honest boundaries

This is an RLM-inspired research environment with bounded structured queries, not a native persistent arbitrary-Python REPL or a faithful RLM implementation. It retains the V2.1 agent loop, existing RSA/ODSA algorithms, and transparent rule-based routing rather than implementing a universal semantic intent router. Primary-first acceptance is a compute policy, not proof that a difficult investigation is complete; explicit deeper investigations and independent checks remain important. Existing discovery memory is state-aware, not a fully integrated protocol-level shared invariant database. Full compiler-driven effect analysis, per-function coverage, semantic cross-component composition, native recursive model calls and independently measured comparative performance are not established by this release. See `VALIDATION.md` for actual tests and environment limitations.
