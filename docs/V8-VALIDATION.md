# V8.0.0 validation

## Executed checks

Environment: Python 3.13.5, local fixture providers; no live inference API calls.

- `PYTHONPATH=src pytest -q tests/test_v8.py`: **18 passed in 0.40s**.
- `PYTHONPATH=src pytest -q`: **274 passed, 1 skipped in 59.85s** (exit code 0).
- `python -m compileall -q src/aarsa`: passed.
- `PYTHONPATH=src python -m aarsa --version`: `AARSA 8.0.0`.
- Offline CLI smoke using `examples/v8-local-review.toml`, `--demo` and `examples/v3-local`: completed with `policy_no_feasible_action` after 118 fixture-provider calls under the 120-call ceiling. Recorded 38 progress observations; no independently verified discoveries or human approvals. This is a software integration check, not a detection benchmark.
- `aarsa inspect SESSION review_v8`: retrieved the structured inventory and summary for the completed smoke session.

## Not established

Real-model security-discovery quality, external Solidity/EVM tool integration, performance on a particular laptop, semantic-analysis completeness, true matched inference compute, empirical advantage over V7 or classical RSA, false-positive rates and any 9+/10 performance claim remain unverified. No real API calls or live-chain operations were made. No real Foundry, Solidity compiler, Medusa, Halmos or Slither integration run was performed here. See V8-RELEASE.md for the precise implementation scope and remaining work.
