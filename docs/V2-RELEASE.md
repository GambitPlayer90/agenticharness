# AARSA 2.0.0 — Evidence-driven evolution

## Install / upgrade

From the extracted `aarsa/` directory:

```sh
pipx install --force .
aarsa --version
aarsa --demo --workspace examples
```

Alternative: `python3 -m venv .venv`, activate it, `pip install -e '.[dev]'`. Use `pytest -q` to run tests. Linux / Python 3.11+ is the supported environment. Existing provider profiles and sessions are not overwritten. V2 adds defaulted schema fields; old evidence lacking state provenance may require re-investigation. Start a fresh V2 session for a fair research comparison or new oracle policy. Do not mix different installed versions on the same active session.

For an offline headless smoke test:

```sh
aarsa --config examples/v2-adaptive.toml --workspace examples run 'Inspect these files' --output-format json
```

`--demo` and the demo provider use fixtures; no live LLM, network API credits or real reasoning capability is involved. The default prompt_toolkit TUI remains, including `/provider`, `/skills`, `/workspace`, `/investigate`, `/chat`, session navigation and cancellation. Use `/mode balanced` for an initial real-provider experiment. API credentials stay outside project configs; the provider endpoint receives task and authorized project context.

## Architecture and changes

| Module | V2 behavior |
|---|---|
| `evolution.py`, `population.py` | Verification-aware positive inheritance, stable claim identities, separate discovery categories and state-specific evidence, negation-sensitive lexical similarity, independent progress signals |
| `engine.py`, `scheduler.py` | K distinct eligible parents where available, blind exploration when no valid parents remain, protected final budget, focus/role plans, answer-only comparison frontier, adaptive width and stopping |
| `verification.py`, `oracles.py` | Independent reconstruction, evidence authenticity vs state applicability, protected oracle inputs, fresh checkout for each configured test, bounded tool-capable adversarial reviewers |
| `selection.py` | Broad candidate coverage, group screening under tight budgets, seeded tournaments or small round robin, reversed-order pair judgments, explicit incomplete/provisional status |
| `workspace.py` | Conservative three-way line merge of independent changes with conflict preflight; strict selected-patch application to original workspace |
| `context.py`, `agent.py` | Priority-aware context eviction, non-destructive parent packet references, merged claim ledger, recorded inheritance, structured response truncation detection |
| `store.py`, `pipeline.py` | Worker-level durable results and generation checkpoints; experimental fixed-width pipeline |
| `providers.py`, `budget.py`, `tokens.py` | Role-specific output caps, per-endpoint session concurrency/RPM controls and backoff, explicit worker/provider routing, optional fallbacks and tokenizer calibration |
| `benchmark.py`, `text_rsa.py` | Text-only RSA control, shared-selection agentic variants, ablations, paired budget sweeps and withheld post-selection grading |

A candidate's execution status is not a verification verdict. Refuted/invalid candidates do not contribute positive parent solutions; negative records retain useful investigation history. Other candidates may be unresolved, disputed, partial or supported by a configured oracle. A blind worker sees no current-run archive or parents. Independent reviewer assessments can increase the progress signal; worker self-declared supported/refuted flips cannot. Answer novelty is exploratory, and reversed-order model preferences are still heuristic, not proof. Stable claim identity is based on deterministic normalization, not full logical equivalence. Archive entries are separated by patch state and independent support, novelty, contradictions or negative knowledge. Context previews may be omitted; original artifacts remain available.

## Configuration

Start from `examples/custom-provider.toml`. All settings below are optional additions/overrides; merge them into the corresponding tables, do not duplicate TOML tables.

```toml
[rsa]
population = 8
parents = 3
generations = 6
min_generations = 2
blind = 2
max_population = 16
adaptive = true
adaptive_roles = true
answer_comparison = true
schedule = "generational"

[budget]
calls = 180
tokens = 2000000
seconds = 1800
concurrency = 4
output_tokens = 8192

[budget.role_output_tokens]
worker = 8192
scout = 1024
review = 2048
compare = 2048

[selection]
broad_coverage = true
result_policy = "auto" # research/security discovery set; other tasks select one
reserve_fraction = 0.20
reserve_calls = 24

[verify]
enabled = true
adversarial = true
agentic = true
experiment_turns = 2
```

Role caps cannot exceed `budget.output_tokens`. Roles and focused providers alter worker allocation, but there is no claim of optimal allocation. Increase context and completion limits together only within the actual model's capabilities. The conservative byte estimator is the default; `tokenizer="calibrated"` opts into empirical estimation from reported usage, or install the optional `tokenizers` extra and specify an exact matching tiktoken encoding. No estimator guarantees remote usage. `sampling_seed` is optional and sent only to the compatible chat adapter; the RSA seed alone controls harness randomness.

### Independent provider routing

`[provider]` remains the simple primary model. Optional `[scout_provider]`, `[verifier_provider]`, `[focused_provider]`, `[[worker_providers]]`, and `[[fallback_providers]]` have the same provider fields. Workers rotate over `worker_providers` if present; focus can use the dedicated provider. Transient failures can trigger configured worker fallbacks; this is not a universal failover guarantee. Every provider requires its own appropriate credentials and pricing for dollar budgets. Treat cross-provider routing as explicit permission to send the authorized task to those endpoints. Per-endpoint limits are session-local, not a cross-process rate-limit service. Use one consistent rate/concurrency configuration for models sharing an endpoint/key environment.

### Protect authoritative checks

```toml
[tools]
execution = "bubblewrap"
allowed_commands = ["python3"]

[verify]
enabled = true
protected_paths = ["tests"]
checks = [["python3", "-m", "pytest", "tests", "-q"]]
oracle_repeats = 2
decisive_oracle = false
```

Protect actual user-owned files/directories/globs, including all test dependencies. Literal file/directory arguments are inferred when present in the baseline. For stronger separation, set `oracle_directory` to a separate user-owned directory, and use `checks = [["python3", "{grader}/verify.py", "{workspace}"]]`. The external oracle is pinned at session creation and not exposed to worker tools; execution is intended to mount grader inputs read-only in Bubblewrap. The verifier checks pinned input bytes, mode and additions before/after execution. The path/mode checks do **not** establish arbitrary test dependency integrity or prevent all test circumvention. A candidate can still influence imports, dependencies, environment and behavior; design black-box independent oracles with appropriate isolation. `trusted` mode is not a sandbox and cannot enforce a security boundary. `decisive_oracle` is off by default and should only be enabled for genuinely decisive checks. Candidate-created tests/reviewer experiments are not automatically authoritative. Reviewers can inspect candidate files and run only permitted tools; reviewer judgments are fallible.

### Optional pipeline

`rsa.schedule = "pipelined"` requires `rsa.adaptive = false`. This experimental fixed-width path allows eligible children to begin once enough preceding-generation candidates finish and pass gates, with a bounded active population. The default strict-generation engine remains preferable for controlled comparisons, repeatability, and adaptive scheduling. Pipelining intentionally changes parent availability; it is not identical to strict RSA or a fully asynchronous adaptive optimizer.

## Benchmark methodology

Example (requires your own task manifest, approved execution permissions and independent grader directories; see README):

```sh
aarsa benchmark tasks.json --modes text_direct text_parallel text_sequential text_rsa direct best_of_shared sequential_shared agentic_rsa_shared adaptive no_archive no_review fixed_compute --repeats 3 --budget-scales 0.5 1 2 --output results.json
```

Text controls use no tool loop, sample uniform distinct parent subsets in text RSA and randomly draw a final candidate. They are an algorithmic control, not a complete reproduction of the original RSA paper. Shared agentic variants use common final comparison policies, but other strategy-specific operations differ. The withheld grader runs after selection and receives `{workspace}`, `{grader}`, and optionally `{answer}` (path to selected answer). Use Bubblewrap for withheld test isolation. Equal ceilings are not equal realized expenditure; matched pairs within 10% are descriptive and require reported usage. Report all runs, including failed or unmatched ones. Do not use the offline fixture as evidence of reasoning superiority. There are no included paid-provider results, contamination guarantees, or scientifically calibrated scheduler scores.

## Remaining research and engineering boundaries

- Selection, novelty, focus and role plans remain heuristics. If budgets or context prevent full judging, selection is explicitly provisional. Group screening can itself err.
- Claim IDs/lexical similarity preserve some distinctions but are not semantic entailment, contradiction solving or learned utility estimation. Cross-population discoveries are review-supported or unresolved, not proven findings. Incompatible patches are not automatically merged into one verified result.
- Line-level three-way merging is conservative, not a language-semantic merge. Overlapping edits may require manual resolution. Candidate patches are never auto-applied.
- Source/state applicability checks establish provenance, not correctness of reasoning; configured test integrity checks are not a general guarantee against malicious candidate behavior.
- Default TUI stays responsive by preserving V1.1's runtime separation. No new cross-hardware latency benchmark is claimed. Legacy optional Textual module, live paid endpoints, actual keyring, matching optional tiktoken encoding and target-machine Bubblewrap are not fully exercised here.
- Hosted models do not expose universal decoding intervention or hidden reasoning. Native model context limits, cost, time and provider-side billing can diverge from reservations; external CLI adapters are trusted text-generation transports.

## Validation

See `tests/test_v2_backend.py` for new regressions derived from the V1.1 audit. The original suite is retained; the progress test was updated to require independent assessment instead of rewarding self-reported status changes. The release checks in `docs/VALIDATION.md` record the actual execution results.
