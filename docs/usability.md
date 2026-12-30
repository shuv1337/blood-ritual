# Job and CLI reference

Start with [the demo](../README.md#try-it). Only `run` and `daemon` execute a job. All commands accept `--json`. Exit codes are 0 for success, 1 for input or execution failure and 2 for usage errors. A manual `run` succeeds only for `Succeeded`.

The prebuilt CLI runs without a compiler. To build from source, use Blood 0.0.28 as pinned in [package.blood](../package.blood).

## Define a job

Pass a single object or `{"jobs":[...]}`. Use a unique `id`, a positive `revision`, a `schedule` and a nonempty `argv`. Unknown fields fail decoding. Disabled jobs still undergo validation. See the [interval and one-shot bundle](../examples/demo-jobs.json) and the [spring gap](../examples/dst-spring-forward.json) and [fall fold](../examples/dst-fall-back.json) jobs.

| Schedule type | Fields and defaults |
|---|---|
| `Interval` | Positive `every_ms`; first match at `anchor_utc_ms` (default 0). |
| `OneShot` | `at_utc_ms` specifies the intended instant. |
| `Cron` | Five-field `expression`; set `timezone` on the job (default `UTC`). |

Cron accepts lists, ranges, steps, English three-letter names, `@hourly`, `@daily`, `@weekly`, `@monthly`, `@yearly` and `@annually`. Day-of-month and weekday use OR when neither field is a bare `*`, including lists and steps. The search for the next match spans up to nine years. In a skipped gap the simulator reports the missing time at its shifted instant. See [DST and execution settings](../README.md#contracts--trust-boundaries).

## Choose what happens after a delay

| `catch_up` | Eligible matches since the last scan |
|---|---|
| `"Skip"` (default) | Only the newest real match, within `misfire_grace_ms` at dispatch (default: one daemon tick). |
| `"Latest"` | The newest real match, regardless of lateness. |
| `{"Bounded":{"max_runs":2}}` | The newest two real matches in chronological order, regardless of lateness. The daemon caps this at 100,000 per job per tick. |

## Dispatch and reload

Set `max_concurrent` on a bundle, e.g. `{"max_concurrent":4,"jobs":[...]}`. The daemon defaults to eight slots. `--max-concurrent N` overrides the bundle, including after reload. Both accept positive integers. Concurrent jobs share one store writer. Each child has its own monotonic timeout and shutdown grace.

`overlap` applies per job ID, including a previous revision still running:

- `"Skip"` (default) discards a new match while that job runs.
- `{"Queue":{"max_depth":2}}` holds two waiting matches. Further arrivals are dropped. The oldest accepted match starts when the job and a global slot are free, even between ticks. Its grace was checked at admission.
- `"Allow"` runs multiple attempts up to the global limit.

With all slots occupied, eligible work waits behind its schedule cursor. Catch-up and grace apply again when capacity returns. A `Skip` match can expire. Skips and queue overflow create no attempts. Queue contents are in memory; the durable watermark remains behind unclaimed work, so a restart re-evaluates it under `catch_up`.

The foreground daemon defaults to 1,000 ms ticks. New repeating jobs start at registration. Past one-shots follow `catch_up`. A positive `--for-ms` sets a deadline. Without it, send SIGINT or SIGTERM to stop. A deadline can expire while the runner waits for a child to exit.

Send SIGHUP to the daemon after replacing the spec. Ritual validates the whole file, including private environment files, before applying it. An unreadable or invalid replacement emits a JSON `reload` error on stderr and leaves the previous plan in use. A valid replacement takes effect immediately. Running jobs keep their original deadlines and finish even if removed. An enabled job with the same ID and revision keeps its cursor and waiting FIFO; queued attempts use the updated command. Increment `revision` to change schedules. Lowering the cap pauses new launches until capacity returns.

## Supply environment variables

```json
{
  "id": "report", "revision": 1,
  "schedule": {"type": "Interval", "every_ms": 60000},
  "argv": ["/usr/bin/true"],
  "env_allowlist": ["LANG"],
  "env_file": ["common.env", "report.env"],
  "env": {"MALLOC_ARENA_MAX": "2"}
}
```

Ritual starts with an empty environment. It copies named host variables, applies files in order (a single string also works), then applies `env`. Later values replace earlier ones. Static keys must be nonempty and contain no `=` or NUL. Values cannot contain NUL. Relative paths resolve from Ritual's working directory, before changing to the child's `cwd`.

Use regular UTF-8 files up to 64 KiB each with private permissions (`0600` or `0400`). No group or world access, final symlinks or special files. Each line is `NAME=value` with a shell-style identifier. Blank lines and whole-line `#` comments are ignored. `export ` is optional, outer whitespace is trimmed, and matching single or double quotes are removed. Additional `=` signs belong to the value. No expansion, escape processing or shell evaluation occurs.

`validate` checks these files. Every dispatch opens and validates them again; rotate by replacing the private file. A bad file at dispatch records `Failed` without spawning. Only a reason category and, for syntax errors, line number appear. A job with nonempty `env` or `env_file` suppresses both child output previews, including on manual runs. Keep secrets out of command lines, allowlist-only job output and the spec itself.

## Inspect a plan

- `validate` checks the entire bundle. Fix all diagnostics before dispatch. Validation does not launch or test the executable.
- `next` returns up to `--count` matches per job (default one) strictly after `--from` (default now). Pass RFC3339 or signed epoch milliseconds within ±9,223,372,036,854 ms.
- `simulate` includes both endpoints and takes at most one million steps. Reports stop with an error above 100,000 records. Within each tick, events sort by intended instant and then job ID. JSON reports include `ok`, `jobs`, `diagnostics` and `events`.
- `--jump at_ms:delta_ms` changes wall time once at an absolute point on the original timeline. Monotonic time keeps advancing. The simulator considers matches since the highest wall time seen. Default grace is `--step-ms` minus one millisecond. Set `--grace-ms 0` for exact ticks. A job's `misfire_grace_ms` overrides the simulation or daemon default.
- Simulated runs finish at the first tick when `--run-duration-ms` has elapsed (default zero). `overlap` defaults to `"Skip"`. Use `"Allow"` or `{"Queue":{"max_depth":1}}` to model parallel or queued work. The oldest waiting job starts before new arrivals.

## Inspect a store

`status` reports the writer probe, counts and revision-specific watermarks. `logs` lists newest claims first, optionally filtered by `--job`. The default `--limit` is 20; accepted values are 1–1,000.

Counts describe retained attempts. By default Ritual compacts above 6,000 terminal attempts to the newest 5,000 by claim ID. `daemon --retain-attempts N` sets a positive target with the same 1,000-attempt slack. Every watermark and every `Claimed`, `Running` and `Unknown` survives rotation. IDs can have gaps. Back up the entire stopped store, including `commit` and whichever journal generation it selects.

| Symptom | Action |
|---|---|
| A second writer reports a locked directory | Inspect `status`. Wait for the writer to exit. Keep the lock file in place. |
| Idle store with `Running` or `Claimed` | Check for surviving children and external effects. Only a writer performs [recovery](phase2-store-and-bench.md#what-survives-a-crash). |
| `Failed` with no PID | Inspect the spawn diagnostic in `stderr_preview`. Check the executable and working directory. |
