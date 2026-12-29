# Blood Ritual

A native, durable scheduler and job runner written in Blood.

Ritual is intended to be the tiny, predictable replacement for cron and ad hoc scheduled scripts on personal and development machines. It is designed for humans and agents: declarative jobs, explicit execution semantics, trustworthy run history, and a clean CLI/MCP API.

**Status:** design and early prototype. Do not run production schedules yet.

## V0.1

- One host, one user, one native daemon; no external database or runtime.
- Calendar schedules (cron-compatible expressions, timezones and explicit DST behavior), interval and one-shot jobs, manual triggers.
- Persist jobs, occurrences, run IDs, outcomes, retries, and an append-only event trail.
- Catch-up policies, overlap policies, timeouts, signal-aware cancellation, bounded subprocess output.
- CLI: validate, add/update, list, next, run, status, logs, pause/resume, cancel, doctor.
- Agent-friendly machine-readable output and local authenticated API; MCP follows after the core contracts are proven.
- Start with deterministic fake-clock tests and disposable local commands. Linux x64/ARM64 and macOS ARM64 are the immediate platform targets.

See [design goals](docs/design.md) for correctness and benchmark gates.
