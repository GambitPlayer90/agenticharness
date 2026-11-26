# V12 validation plan and acceptance mapping

## Local regression mapping

| Review item | Regression coverage |
|---|---|
| Address checksum compilation | Typed hex test and optional real-solc compile test |
| Current build-info routing | Worker-local generated artifact, revision consistency and sibling rejection |
| Incorrect feedback and lead loss | Five outcome classes, duplicate output, invalid then later observation, raw command verification |
| Counterexample minimization | Exact property/reason/artifact gate; controller cap and unrelated witness rejection |
| Missing semantic operations | Unary mutations, compound prior value, deletion index, native integer division, convergence vs coverage; optional real compiler AST |
| Weak compatibility | Reject unadjudicated cross-target and cross-mechanism combinations |
| Diversity | Five families at width two, explicit inventory and reserve |
| Disconnected scheduler | Actual local mock-adapter command, parsed result, eligible parent review proposal, missing-evidence exclusion, shared terminal read model |
| Parent configuration | K=1, K=2, K=4 distinct parent IDs and evidence digest identities; insufficient width cannot invent parents |

Run `python -m pytest -q` after installing `.[dev]`. `tests/test_v12.py` contains local/synthetic fixtures; the test using a mock Medusa executable validates the actual process/campaign/evidence plumbing, not Medusa's fuzzing behavior. Two V12 tests use actual `solc --standard-json` if installed; one compiles a generated harness against a minimal interface stub (not a Foundry runtime), and the other analyzes a real compiler AST. Run with `AARSA_REQUIRE_SOLC=1 python -m pytest -q tests/test_v12.py` to require the compiler. The new compiler CI workflow installs solc 0.8.26 and sets this flag. The existing real-toolchain CI is retained.

No paid API calls, external targets, mainnet fork campaigns, or independent multi-protocol benchmark were run for this release. The local real-compiler and real-Foundry integration checks are environment-dependent; the recorded release test output identifies skips. Do not interpret test counts as detection accuracy. The existing V8.1/V9 study protocols remain the starting point for matched-budget experiments.
