# Migrating to V13

## Fresh installation

Install V13 in a new virtual environment when running controlled comparisons:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
aarsa --version
pytest -q
```

Use `examples/v13-security.toml` as a reviewed starting point. Command execution remains disabled in that example.

## Existing sessions

Opening an existing session read-only never performs DDL. V12.1 security state is displayed as legacy, read-only context and cannot promote a V13 finding. Opening or resuming a compatible session through a writable V13 store applies the forward-only schema migration under a SQLite transaction. The original metadata and artifacts are retained.

For research comparisons, start a fresh V13 session. Do not mix V12.1 model-authored discovery state with a V13 condition.

## Configuration changes

- Set `policy.kind = "contextual_v9"` to enable V13 phase portfolios. Classic remains a matched-budget control.
- `security.phase_budget` must contain model, exploration, experiments, falsification and validation fractions summing to 1.
- `security.max_execution_steps`, `plateau_window` and `plateau_epsilon` are now enforced.
- `tools.approval_mode` is `configured` by default. Choose `interactive` only when a human or second terminal will resolve requests.
- Continued sessions require the same approval mode as the current permission configuration.

The legacy `aarsa.tui` import remains temporarily available but emits a deprecation warning. Use `aarsa.terminal.TerminalApp` for integrations.

