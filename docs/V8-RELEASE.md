# AARSA 8.0.0 — Auditable research and evaluation

V8 builds on the supplied V7.0.0 archive. This is an incremental release, not a certified 9/10 auditor or a complete implementation of the proposed long-term V8 research architecture. No model or live smart-contract benchmark scores are inferred from software tests.

## Changes

| Component | Implementation | Meaning and limit |
|---|---|---|
| Policy selection | `contextual_v8` (CLI, configuration, terminal, benchmark) | V7 `contextual`, classic, Bayesian and hybrid controls remain selectable. |
| Objective | `contextual_policy.py` | `first_success` discounts subsequent proxy progress by the sampled first-action proxy; `distinct_findings` uses additive marginal progress. Neither is a probability of vulnerability discovery. |
| Rewards | `investigation_v8.py` | Deduplicate trace checks by recorded property fingerprint; no reward for mere campaign completion; bounded source, record-kind and protected-oracle credit. Property fingerprint novelty is not semantic novelty. |
| Revisit accounting | `investigation_v8.py`, `adaptive_v7.py` | Count revisits by domain/operator/niche, not parent-dependent action identity. Different paraphrases and niches can still refer to the same question. |
| Archive control | `adaptive_v7.py` | V8 honors `rsa.archive=false` for behavior archive construction/use. V7's historical behavior is retained for comparison. |
| Review inventory | `review_v8.py` | Pinned source/document inventory, typed research records, exact claim/context/patch groups, source anchors, invalid references, competing variants, and required manual checks. Available from the result summary and `inspect SESSION review_v8`. Source overlap is not proof of equivalence. |
| Semantic-analysis reporting | `review_v8.py` | Reports the cached source-matched AST index and unindexed source paths when available, rather than implying all source is semantically analyzed. No new symbolic execution engine, alias analysis, dynamic dispatch resolution, or cross-contract proof. |
| Exact trace checks | `property_lab.py` | `sum_equal`, `series_equal`, `series_le`, `series_ge`, `delta_equal`; exact rational values, length checks, bounded series; evaluates existing local trace data only. |
| Benchmarking | `evaluation_v8.py`, `benchmark.py` | Paired, reported-token comparisons at identical task/seed/tier and pinned input identity; excludes fixtures, unreported usage, mismatched environments and missing security grades. Keeps the existing hidden-grader model. |
| Sample config | `examples/v8-local-review.toml` | Starts without subprocess permissions, web tools or edits. Explicitly configure a provider for non-demo use. |

## Install and exercise

```sh
python -m pip install -e '.[dev]'
aarsa --version
python -m pytest -q
aarsa --config examples/v8-local-review.toml --demo --workspace examples/v3-local run 'Review the local counter fixture' --output-format json
```

For a real model, replace the sample provider/model/key environment settings. Choose only a local workspace for which you have authorization. Do not send private source or findings to an unapproved provider. For local tool use, follow the existing permissions guide and prefer an isolated environment with no wallet credentials, unrelated secrets or network access. V8 adds no live-chain operations or exploit-execution automation. Existing tool adapters remain subject to their original explicit permissions.

```sh
aarsa --config examples/v8-local-review.toml --workspace /path/to/authorized-project run 'Review the documented protocol properties and local source' --output-format json
aarsa inspect SESSION_ID review_v8
aarsa inspect SESSION_ID compute
```

V8 sessions continue to use `v7/progress` and `v6/outcomes` metadata keys for compatible inspection and recovery; rows identify the reward version and V8 has a distinct checkpoint schedule. Start a **new** session when switching policies. Do not attempt to rewrite the immutable configuration of a V7 session.

## Review semantics

`source_linked`, `local_trace_observed`, `contested_or_negative`, `provenance_incomplete` and `unresolved` describe evidence availability, not vulnerability severity, correctness or submission eligibility. Document paths are candidate documentation/review reports, not automatically authenticated authority. An exact source read does not mean the researcher understood the source. Each hypothesis group retains candidate variants and counterevidence. Exact structural identity includes assumptions, baseline and patch; overlapping exact anchors only link related groups. No automatic human approval is recorded. A human must independently confirm protocol intent, reproduce relevant observations, check controls and assess scope and impact. The existing CLI adjudication mechanism remains separate.

## Exact trace operations

Given exact number fields in an already recorded local JSON trace:

- `sum_equal`: sum the left series and compare to a scalar right field.
- `series_equal`, `series_le`, `series_ge`: compare corresponding entries of two equal-length nonempty series.
- `delta_equal`: compare successive differences of two equal-length series (at least two samples). `violating_indices` are zero-based indices in the compared sequence of differences.

No arbitrary expressions, transactions, search for inputs, RPC calls, or float arithmetic are introduced. Existing checks remain unchanged. A passing or violating sample is not an independent specification or a proof.

## Evaluation protocol

Use a withheld grader outside the workspace. Start from the same pinned tasks and provider settings with multiple seeds and budget tiers. Use authorized local fixtures, including clean controls. Choose an isolated environment; trusted subprocess mode is not a sandbox and cannot guarantee grader confidentiality. For example, with a separately configured, explicitly authorized local test environment:

```sh
aarsa --config bench.toml benchmark manifest.json --modes direct best_of sequential rsa contextual contextual_v8 --repeats 3 --budget-scales 0.5 1 2 --output results.json
```

`v8_security_pairs` compares reported token totals within 10% for non-fixture runs, and reports matched roots, rejected and unresolved claims and exclusion counts. It does not match private reasoning compute or guarantee provider determinism. Excluded pairs remain in the benchmark rows. The grader defines root-cause labels; counts from fixtures or mock graders are not evidence of live performance. No 9+/10 ratings are assigned.

## Remaining work

The initial requested target was much broader than this release. It still requires independent validation of a persistent semantic protocol model, mandatory comprehension of authoritative specifications and previous audits, full hypothesis-centric RSA scheduling, semantics-aware root-cause deduplication, stronger semantic program analysis, a closed-loop experiment controller with independently measured local compute resource budgets, real external tool and model tests, and appropriately designed blind evaluation. V8 provides a provenance/review and evaluation foundation; it does not claim that these remaining capabilities are implemented or that detection quality is superior to V7.
