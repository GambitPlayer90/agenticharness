# Validation record — AARSA 10.0.0

V10 validation covers software behavior, not autonomous-auditor performance.

The focused acceptance suite verifies:

- external input propagation through an internal actual-to-formal edge, explicit return, matched return-to-callsite edge and state-write sink;
- bounded call-context matching prevents one callsite's parameter fact from contaminating a different callsite's result;
- semantic surfaces and data-flow witnesses seed distinct exploit families;
- compatibility-gated RSA produces structured children while retaining unexecuted authority labels;
- scaling lanes require exact commands, configuration, replayable prefixes, state/value deltas and paired controls;
- Pareto selection preserves mechanism diversity even when one vector dominates another.

Validated on Linux with Python 3.12:

- `python -m compileall -q src scripts`: passed;
- `pytest -q`: **293 passed, 1 skipped, 0 failures** in 39.63 seconds;
- PEP 517 wheel build: passed as `aarsa-10.0.0-py3-none-any.whl`.

Reproduce with:

```bash
python -m compileall -q src scripts
pytest -q
python -m build
```

The exact regression result is also recorded in `V10-TEST-RESULTS.txt`. No precision, recall, exploitability or world-class performance statement follows from these checks.
