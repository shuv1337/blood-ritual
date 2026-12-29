# Ritual: initial design brief

## Product

Cron gives us time-based dispatch but no durable run lifecycle, no recovery story, and little introspection. Ritual should be a lightweight, native Blood service that can replace our scattered personal cron jobs and systemd timers in stages, then become a trustworthy scheduling surface for S2Code/PM, Executor, and future local agents. Avoid a heavyweight distributed orchestrator before the single-host semantics work.

## Core contracts

- Jobs are declarative, versioned, stable-ID records with command argv, cwd, explicit environment allowlist/references, timezone, schedule, retry/timeout policy and overlap policy. No implicit shell; an explicit shell command is a separate opt-in.
- A UTC occurrence key (job ID, schedule revision, intended instant) is unique and durable. Store next occurrence and atomic claim before spawning. Persist attempt identity, pid/start identity, timestamps, result and bounded stdout/stderr. Never claim exactly-once external side effects: ambiguous crash-after-spawn gets an explicit unknown state. Retries must be policy-controlled, and non-idempotent jobs default to no silent replay.
- Calendar time determines due occurrences; monotonic time drives sleep, leases, durations and timeouts. Specify DST gaps/folds, clock adjustment, missed runs (skip, latest, bounded catch-up), backoff, max concurrency and per-job overlap (skip, queue, allow).
- Local state only at first: evaluate native Blood sqlite and append-only journal, choose an atomic store based on recovery evidence. Single daemon lock, durable transaction boundary, schema migration/backup/recovery, retention caps.
- Use Blood clock/filesystem/process/Random service seams and failure layers for deterministic simulated runs. Property/model tests should cover time jumps, simultaneous triggers, duplicate occurrence IDs, crash between commit and spawn, signal escalation, queue starvation, restart and corrupted/missing state.
- User-mode daemon only, UNIX socket with owner-only permissions, typed RPC; no network listener or secrets written to logs. CLI outputs human and structured JSON; MCP exposes narrow read/plan/run/pause operations with authorization boundaries, never arbitrary shell through a generic tool.
- Compare cold startup, idle RSS/PSS, wakeups, scheduling jitter, run latency and crash-recovery throughput against cron/systemd timers with identical synthetic workloads. Measure on shuvdev and shuvmbp later; publish reproducible script/results, not marketing claims.

## Milestones

1. Pin Blood 0.0.26; read exact guide, standard-library, build help, current task/process/clock/SQLite APIs. Build a pure-Blood schedule/occurrence engine and deterministic tests (cron grammar, UTC calendar, gaps/folds and catch-up).
2. Single-process daemon, durable store, safe subprocess lifecycle, CLI and fixtures. Test real restart and cancellation in isolated temporary state only.
3. Local RPC/MCP and agent handoff paths. Add shuvdev and shuvmbp native packages; macOS ARM64 later. Import/export existing jobs read-only and dry-run diff; migrate individually only after readiness approval.
4. Optional DAGs/dependencies, job groups, artifacts, notifications, a native UI, cross-host scheduling and leases as separately scoped features. No production cron migration or fleet daemon startup without explicit approval.
