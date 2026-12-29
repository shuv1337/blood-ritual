# Blood Ritual

A native, durable scheduler and job runner written in Blood.

Ritual is intended to be the tiny, predictable replacement for cron and ad hoc scheduled scripts on personal and development machines. It is designed for humans and agents: declarative jobs, explicit execution semantics, trustworthy run history, and a clean CLI/MCP API.

**Status:** Phase 2 adds a foreground, single-user daemon and durable manual runs. Only `run` and `daemon` execute job commands. The planner and simulator remain side-effect free. No service installation or access to live cron or systemd schedules is required.

## Quickstart

Use Blood **0.0.26** and an installed IANA zoneinfo database. On Linux x86-64:

```sh
B=/home/shuv/.blood/versions/0.0.26-linux-x86_64/blood
export TMPDIR=/mnt/data/tmp XDG_CACHE_HOME=/mnt/data/cache/blood-ritual
export BLOOD_PKG_CACHE="$XDG_CACHE_HOME/pkgs" BLOOD_JOBS=2
mkdir -p "$TMPDIR" "$BLOOD_PKG_CACHE" /mnt/data/build/blood-ritual
R=/mnt/data/build/blood-ritual/ritual
"$B" pkg fetch
ionice -c3 nice -n 19 "$B" test
ionice -c3 nice -n 19 "$B" build ritual.main --release -o "$R"
```

## CLI demo

```sh
"$R" validate examples/demo-jobs.json
"$R" next examples/dst-spring-forward.json --from 2026-03-08T00:00:00Z --count 2
"$R" next examples/dst-fall-back.json --from 2026-11-01T00:00:00Z --count 2 --json
"$R" simulate examples/demo-jobs.json --from 0 --to 4000 --step-ms 1000 --run-duration-ms 2500
"$R" simulate examples/demo-jobs.json --from 0 --to 4000 --jump 2000:-1000 --json
```

Pass a single job or `{"jobs":[...]}`. Required fields are `id`, positive `revision`, `schedule` and a nonempty `argv`. The examples cover all three schedule shapes. Increment the revision when changing a schedule: the stable key is `id@r<revision>@<intended UTC ms>`. Disabled jobs are validated and omitted from scheduling. All three commands accept `--json` (`ok`, `jobs`, `diagnostics`, `events`); exit codes are 0 for success, 1 for input or evaluation failure, 2 for usage.

- `next` returns up to `--count` occurrences **per job** strictly after `--from` (defaults: 1, now). Intervals begin at their anchor (default Unix epoch). Times are RFC3339 or signed epoch milliseconds in Blood's nanosecond timestamp range (±9,223,372,036,854 ms).
- Cron uses five fields, lists, ranges, steps, English three-letter names and `@hourly`, `@daily`, `@weekly`, `@monthly`, `@yearly` or `@annually`. Day-of-month and weekday combine with OR when neither field is a bare `*`, including steps and lists. Impossible dates yield no match within a nine-year search.
- Zones default to UTC. `dst_gap` defaults to `Skip`; `ShiftForward` moves 02:30 to 03:30 for a one-hour gap. A skipped gap is reported at its shifted instant; a real match there takes priority. `dst_fold` selects `First` (default), `Second` or `Both` for all cron jobs. Set `"dst_fold":"Both"` to maintain a sub-daily cadence through the repeated hour.
- `simulate` includes both endpoints, with a default 1,000 ms step. `--jump at_ms:delta_ms` changes wall time once at an absolute point on the original timeline. Monotonic time continues unchanged. Runs finish on the first tick after their duration elapses (default zero, immediate). FIFO work starts before new arrivals. Overlap defaults to `Skip`; `Allow` and `{"Queue":{"max_depth":1}}` are alternatives.
- Each tick considers the window since the highest wall time seen. `catch_up` defaults to `Skip`: only the newest non-gap match can run, and only within `--grace-ms N` of its intended time. Simulation defaults to the step minus 1 ms, so a 1,000 ms step accepts matches up to 999 ms late even after a clock jump. Use `--grace-ms 0` for exact ticks (the engine default). `Latest` and `{"Bounded":{"max_runs":2}}` retain the newest one or N matches regardless of grace.
- Output is ordered by intended instant, then job ID within each tick. Simulations are limited to one million steps and reports to 100,000 records.

## Run disposable jobs

Use a trusted spec and private local directory. This example executes `echo` jobs:

```sh
D=$(mktemp -d /mnt/data/tmp/blood-ritual-demo-XXXXXXXX)
"$R" run examples/demo-jobs.json --job heartbeat --state-dir "$D" --json
"$R" daemon examples/demo-jobs.json --state-dir "$D" --tick-ms 100 --for-ms 2500
"$R" status --state-dir "$D" --json
"$R" logs --state-dir "$D" --job heartbeat --limit 5 --json
```

- `run` uses the current UTC millisecond as the intended time, requires an enabled job, and returns one attempt (exit 0 only for `Succeeded`). The manual run leaves the schedule cursor alone. A matching occurrence key cannot run twice.
- `daemon` runs until SIGINT, SIGTERM or the optional positive `--for-ms` deadline. `--tick-ms` defaults to 1,000. New repeating schedules start at registration; past one-shots follow `catch_up`. Optional `misfire_grace_ms` overrides the default `Skip` grace (one tick in the daemon; the simulation setting in `simulate`).
- Phase 2 executes one job at a time, in spec order. Long jobs delay later ticks, which apply catch-up. The simulator models parallel overlap and queue policies; the daemon has a single execution slot. `run` and `daemon` require exclusive access to the same store.
- `status` and the daemon's shutdown summary report the schema, active writer, revision-specific watermarks and attempt counts. `logs` lists newest claims first, optionally filtered by `--job`, with a default limit of 20 (1–1,000). Both can read a running daemon. After a crash the first exclusive opener repairs the journal and records unfinished work as `Unknown`. Check external effects before manually retrying.
- Use absolute executable paths for predictable lookup. `argv` is passed directly, `cwd` defaults to the caller's directory, stdin is null, and only named `env_allowlist` variables are passed. Jobs run with your permissions. Keep secrets out of command output: previews persist up to 4 KiB per stream. `timeout_ms` defaults to 60,000.

See [store, recovery tests and synthetic measurements](docs/phase2-store-and-bench.md) for the durability boundary, limits and benchmark procedure.

## V0.1 goals

- One host, one user, one native daemon; no external database or runtime.
- Calendar schedules (cron-compatible expressions, timezones and explicit DST behavior), interval and one-shot jobs, manual triggers.
- Persist jobs, occurrences, run IDs, outcomes, retries, and an append-only event trail.
- Catch-up policies, overlap policies, timeouts, signal-aware cancellation, bounded subprocess output.
- CLI: validate, add/update, list, next, run, status, logs, pause/resume, cancel, doctor.
- Agent-friendly machine-readable output and local authenticated API; MCP follows after the core contracts are proven.
- Start with deterministic fake-clock tests and disposable local commands. Linux x64/ARM64 and macOS ARM64 are the immediate platform targets.

See [design goals](docs/design.md) for correctness and benchmark gates.
