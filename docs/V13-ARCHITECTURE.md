# AARSA V13 architecture

V13 keeps AARSA's general conversation, provider, workspace, evidence, budget, RSA and contextual-controller layers. The `security` cartridge remains optional and lazily loaded. The architectural change is authority: model output is a proposal; only host code can convert immutable observations into security state.

## Authority boundaries

| Layer | May do | Cannot do |
|---|---|---|
| Model | Propose protocol fragments, hypotheses, abstract intent sequences, concrete call plans and experiment bindings | Set status, provenance, validation, control/replay success or reportability |
| Tool runner | Read authorized evidence and execute operations inside the configured workspace envelope | Expand commands, paths, network, edit or execution permissions |
| Security ledger | Append content-addressed typed records and lineage links | Rewrite or delete prior security evidence |
| Host reducer | Derive lifecycle gates from campaigns, command bytes, source integrity, feedback and reviews | Treat consensus, static score or model confidence as proof |
| Human | Configure scope, tools, budgets and approvals; adjudicate applicability | Accidentally grant authority through prompt text |

`security_records` and `security_links` are append-only application tables. Record identities hash the session, record kind, worker and canonical body. Raw record bodies are also stored in the artifact store. V12.1 discovery metadata remains readable but is labelled `legacy_untrusted` and never enters V13 promotion.

## Lifecycle reducer

The reducer reconstructs each hypothesis from lineage-scoped records on every worker read and from the host-global ledger for final aggregation:

1. `proposed` — source-grounded hypothesis exists.
2. `executable` — abstract intent has a bounded concrete EVM materialization.
3. `observed` — a managed campaign explicitly bound to that materialization produced a named comparison violation and native counterexample artifact.
4. `controlled` — a compatible distinct campaign on the same hypothesis and baseline produced the linked bounded negative control.
5. `replayed` — the configured number of distinct campaign workers reproduced the exact witness from replay bundles.
6. `reportable` — one immutable support bundle selects exact materialization, witness, control, replay and impact records and a bundle-scoped adversarial review supports it with cited bundle-owned evidence.

The bundle digest excludes unrelated hypothesis history, so later experiments cannot churn a reviewed finding. Valid supporting and contradicting assessments of the same bundle produce `disputed`; a completed evidence chain without a supporting assessment remains `inconclusive`. Invalid or technically failed review attempts do not poison the evidence bundle. Generated-harness command observations may be `chain_bound` after baseline and campaign-provenance validation, but are never relabelled as the current verifier checkout. Records survive every transition.

## Scheduling coexistence

The existing `contextual_v9` controller still owns proposal dispatch. The V13 security scheduler adds a host-side phase assignment and action filter:

- configured model, exploration, experiment, falsification and validation fractions;
- call, token and configured-cost enforcement within the existing global ceiling, including active admission leases and operator-aware minimum viable plans;
- least-observed-niche minority reserve;
- family-local plateau stopping;
- deterministic bounded sequence variants.

Classic/benchmark policies retain the ordinary global budget, preventing the V13 portfolio from silently changing baseline conditions.

## Frontends

The prompt-toolkit terminal remains the maintained frontend. The old Textual implementation is isolated in `legacy_tui.py`; `aarsa.tui` is a deprecation shim only. CLI aliases continue to route to the maintained terminal. Security views and final `Result.discoveries` consume the same reducer projection.

