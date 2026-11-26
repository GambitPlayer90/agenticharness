# Validation record — AARSA 9.0.0

The final source tree was validated on Linux with Python 3.12 using `python -m compileall -q src scripts` and `pytest -q`:

- **289 passed, 1 skipped, 0 failures** in 41.47 seconds.
- A separate coverage run completed with the same **289 passed, 1 skipped** result and **80% aggregate statement coverage** across `src/aarsa`.
- The PEP 517 wheel built successfully, installed into an isolated environment, and reported both CLI and package version **9.0.0**.

V9-focused acceptance tests cover:

- source-matched semantic events, interaction-before-write, asset-flow and authority-review targets;
- semantic targets entering the `contextual_v9` frontier;
- mandatory source evidence for findings;
- mandatory paired positive and negative commands for reproductions;
- shared `/semantics` backend read model and rendered prompt-toolkit inspector;
- empirical-readiness rejection of fixtures and acceptance of a structurally eligible multi-cluster table;
- versioned contextual policy state with compatibility mirrors through existing policy regressions.

The local environment did not contain Forge, solc, Slither, Wake, Echidna, Medusa or Halmos. The real-tool smoke script therefore reported their absence and the strict real-tool workflow was not claimed as locally passed. Use the included GitHub workflow or execute the script in the intended thesis environment and retain its JSON artifact.

No live inference provider, independently adjudicated vulnerability benchmark, real protocol exploit, precision/recall result or empirical test-time-scaling advantage was established by this build. Unit and integration tests establish software behavior only. The exact final regression count is recorded in `V9-TEST-RESULTS.txt`.

