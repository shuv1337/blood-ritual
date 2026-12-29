# Job and CLI reference

Start with [the demo](../README.md#try-it). Only `run` and `daemon` execute a job. All commands accept `--json`. Exit codes are 0 for success, 1 for input or execution failure and 2 for usage errors. A manual `run` succeeds only for `Succeeded`.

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

The daemon runs jobs one at a time. If a slow job delays a `Skip` run past its grace period, the daemon drops that run. The schedule watermark advances, but the journal has no attempt for that run. Raise `misfire_grace_ms` or set `"catch_up": "Latest"` to run the newest match regardless of delay.

The foreground daemon defaults to 1,000 ms ticks. New repeating jobs start at registration. Past one-shots follow `catch_up`. A positive `--for-ms` sets a deadline. Without it, send SIGINT or SIGTERM to stop. A deadline can expire while the runner waits for a child to exit.

## Inspect a plan

- `validate` checks the entire bundle. Fix all diagnostics before dispatch. Validation does not launch or test the executable.
- `next` returns up to `--count` matches per job (default one) strictly after `--from` (default now). Pass RFC3339 or signed epoch milliseconds within ±9,223,372,036,854 ms.
- `simulate` includes both endpoints and takes at most one million steps. Reports stop with an error above 100,000 records. Within each tick, events sort by intended instant and then job ID. JSON reports include `ok`, `jobs`, `diagnostics` and `events`.
- `--jump at_ms:delta_ms` changes wall time once at an absolute point on the original timeline. Monotonic time keeps advancing. The simulator considers matches since the highest wall time seen. Default grace is `--step-ms` minus one millisecond. Set `--grace-ms 0` for exact ticks. A job's `misfire_grace_ms` overrides the simulation or daemon default.
- Simulated runs finish at the first tick when `--run-duration-ms` has elapsed (default zero). `overlap` defaults to `"Skip"`. Use `"Allow"` or `{"Queue":{"max_depth":1}}` to model parallel or queued work. The oldest waiting job starts before new arrivals.

## Inspect a store

`status` reports the writer probe, counts and revision-specific watermarks. `logs` lists newest claims first, optionally filtered by `--job`. The default `--limit` is 20; accepted values are 1–1,000.

| Symptom | Action |
|---|---|
| A second writer reports a locked directory | Inspect `status`. Wait for the writer to exit. Keep the lock file in place. |
| Idle store with `Running` or `Claimed` | Check for surviving children and external effects. Only a writer performs [recovery](phase2-store-and-bench.md#what-survives-a-crash). |
| `Failed` with no PID | Inspect the spawn diagnostic in `stderr_preview`. Check the executable and working directory. |
