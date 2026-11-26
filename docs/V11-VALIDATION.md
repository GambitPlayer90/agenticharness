# Validation record — AARSA 11.0.0

V11 validation establishes software behavior and packaging only. It does not establish autonomous vulnerability-discovery performance.

The focused acceptance suite verifies:

- field-sensitive mapping paths remain distinct inside interprocedural assignments;
- literal storage indices are disjoint while dynamic index relations remain may-aliases;
- dominance, post-dominance, control dependence and natural-loop recovery;
- generic precision, derived-state, composite-identity, attacker-created-counterparty and round-trip obligations;
- Yul storage/delegate effects and bounded bytecode selectors/effects/control blocks;
- storage-layout collision surfaces;
- advanced obligations seed distinct exploit families;
- managed observations update evidence/reachability/state novelty without erasing mechanism diversity;
- Foundry harnesses contain positive and causal-control executions with snapshot isolation.

Validated on Linux with Python 3.12:

- `python -m compileall -q src scripts`: passed;
- `pytest -q`: **298 passed, 1 skipped, 0 failures** in 39.06 seconds;
- isolated PEP 517 wheel build: passed as `aarsa-11.0.0-py3-none-any.whl`.

Reproduce with:

```bash
python -m compileall -q src scripts
pytest -q
python -m build
```

No benchmark score is inferred from these checks. Precision, recall, exploit completeness, time-to-first-valid-counterexample and comparative scaling gains require independently adjudicated evaluation.
