# AARSA V1 release notes

## V1.0.1: custom-provider hotfix

- `/provider` now requires only the API base URL, exact model ID and masked API key. The app manages credential variable names automatically. No provider-specific parameters are required for standard OpenAI-compatible Chat Completions.
- Compact centered dialog, explicit high-contrast labels and focused inputs, keyboard traversal, cancellation and actionable field-specific error messages. Both terminal frontends share one validator. Advanced API dialects/settings remain available in CLI/TOML.
- Credentials are process-local; switching endpoints cannot implicitly reuse the previous key. Newly supplied keys have separate environment references so existing sessions are not overwritten. No live connectivity request occurs on Save.
- Added mocked HTTP adapter verification and keyboard/rendering regression tests at three terminal sizes. The optional Textual frontend remains untested locally. RSA, scheduling, selection and skill discovery are unchanged.
- Upgrade with `pipx install --force .` from the extracted source directory, or `python -m pip install --upgrade .` in the existing virtual environment. Verify using `aarsa --version`.

## What changed from v0.1.1

- Selection: explicit unknown/pass/fail distinctions, exclusion of hard failures, finalist replacement, protected final-phase reservations, diversity-aware shortlisting, two-order comparative judging, equal-coverage fallback, preservation of the selected answer by default. Optional synthesis does not change the chosen patch.
- Adaptive compute: deterministic approximate concept clustering, claim-level supporting/counterevidence transitions, progress-per-token measurement, targeted unresolved-hypothesis allocation, affordability-based population changes. The scheduler is heuristic, not a learned optimal policy.
- RSA: K-parent recombination, blind exploration, lineage and archive remain intact. Context compaction preserves lineage and retrievable artifacts; targeted workers anchor a parent but still select distinct parents.
- Evidence: claim-level adversarial assessments with validated visible references, independently repeated executable checks, explicit replay/integrity/oracle outcomes and persisted comparison traces.
- Providers: explicit tokenizer/window configuration, bounded transient-error retries charged against the same budget, compatible custom endpoints and keys, optional independently configured scout and reviewer providers.
- Benchmarks: preserve explicit adaptive/ablation scales, paired seeds, repeat/order control, budget sweeps and actual realized usage reporting. Equal ceilings are not matched realized compute.
- Engineering: dedicated engine event-loop thread, fast default prompt_toolkit terminal with real keyboard integration tests, bounded event polling, nonblocking stop/steer, persisted SQLite sessions, optional Textual frontend and headless mode. Original dark/lime/lavender palette retained.
- Agent Skills: auto-discovery beneath `~/.agents`, searchable `/skills` picker, explicit selection, immutable per-session instruction and text resource snapshots, read-only resource tools, headless configuration and manifest inspection. No automatic execution or permission escalation.

## Validation scope

The offline fixture and HTTP mock tests validate behavior, not intelligence. The default terminal is tested using prompt_toolkit's real input pipeline with pipe input and a nonphysical terminal output. Measured response latency is local to that test; it is not a comparative Codex benchmark. The optional Textual dependency, live model providers, actual tokenizers and Linux namespace behavior still require environment-specific testing. See README for detailed safety boundaries.

## Upgrade

Install this package in a new virtual environment or upgrade the previous editable installation. Existing session config fields retain defaults for newly introduced settings; completed sessions retain their recorded results and unfinished sessions resume from committed generations. Back up `~/.local/state/aarsa` before upgrading. Active skills are never loaded automatically into existing session snapshots. The default TUI is now prompt_toolkit; `aarsa textual` retains the old alternative and `aarsa chat` the inline interface.
