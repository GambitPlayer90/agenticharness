# V13 validation

Validation is layered so architecture claims are not confused with vulnerability-detection claims.

## Executed release checks

- Full source suite: **335 passed, 3 skipped** on Python 3.12.
- V13.0.1 regressions cover model self-promotion rejection, materialization-bound witness validation, compatible control baselines, immutable support bundles, bundle-scoped Verifier assessments, conflicting review handling, blind-sibling projection isolation, report-owner evidence, withheld grading with finding bundles, read-only migration, interactive approval durability and paused clocks, content-addressed replay bundles, pristine checkout enforcement, strict native schemas, findings rendering and phase admission leases.
- Every prior V12.1 regression remains in the same suite.

Skipped checks are optional environment/tool tests; a skip is not a pass. The release process separately builds an sdist and wheel, installs the wheel into a clean target, checks `aarsa --version`, runs an offline CLI smoke, verifies no stale version strings in runtime code and hashes the final archive.

## Required empirical evaluation

`aarsa.security.evaluation.compare_v13` requires every case to contain exactly four matched-budget conditions:

1. single agent;
2. equal-budget parallel agents;
3. V12 methodology ablation;
4. full V13.

Labels and oracle material remain outside the discovery packet and scoring happens only after a sealed run. Use held-out, time-split protocols with pinned revisions and identical call/token/time ceilings. Report true findings, reported findings, reproduced findings and time to first reproduced finding. Until those experiments are run, V13 makes no precision, recall, superiority or “world-class detection” claim.

## Threat model tests to retain

- malformed or extra model fields;
- fabricated campaign IDs, command evidence and graph revisions;
- cross-sibling record reads;
- same-worker “independent” replay;
- replay with mutable non-baseline files or production-source changes;
- impact runs unrelated to the supporting hypothesis;
- resume/continue with a changed permission or approval envelope;
- approval cancellation, denial and timeout;
- native schema compatibility through real provider tool validation.

