<div align="center">

# Blood Ritual

**Claim the run. Start the job. Remember what happened.**

**v0.2.0** · A native [Blood](https://blood-lang.org) scheduler for one user on one host.<br>
Try `next` to see both 1:30 a.m. runs when the clocks fall back.

<img alt="Blood 0.0.26" src="https://img.shields.io/badge/Blood-0.0.26-c4281c?style=flat-square&amp;labelColor=1a0506"> <img alt="Pure Blood · Zero FFI" src="https://img.shields.io/badge/Pure%20Blood-Zero%20FFI-c4281c?style=flat-square&amp;labelColor=1a0506"> <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-c4281c?style=flat-square&amp;labelColor=1a0506"></a><br>
<img alt="47 tests" src="https://img.shields.io/badge/tests-47-c4281c?style=flat-square&amp;labelColor=1a0506"> <img alt="Release binary: 1,018,992 bytes" src="https://img.shields.io/badge/release-1%2C018%2C992%20bytes-c4281c?style=flat-square&amp;labelColor=1a0506">

[What you get](#what-you-get) · [Numbers](#numbers) · [Try it](#try-it) · [Architecture](#architecture) · [Trust boundaries](#contracts--trust-boundaries) · [What works](#what-works) · [Limits](#what-doesnt-yet)

</div>

> [!IMPORTANT]
> **Use disposable jobs and private local state.** Keep production cron jobs and systemd timers in place. Ritual runs commands with your permissions.

## What you get

- **A preview of time.** Check a cron expression against an IANA timezone. Simulate a clock jump, a missed run or a full queue without starting a process.
- **A durable answer after a crash.** Ritual commits each claim before spawn. If the result is uncertain, the next writer records `Unknown` and leaves the decision to you.
- **Room for a slow job.** The daemon supervises eight children by default. Skip overlaps, queue them in order or allow parallel runs. Reload a validated bundle with SIGHUP.
- **Private inputs and bounded history.** Read private environment files at dispatch. Keep the newest 5,000 finished attempts plus all uncertain work and schedule watermarks.
- **One executable.** Run a job now or keep the foreground daemon open. Inspect committed attempts from a second terminal. Every command accepts `--json`.

## Numbers

**v0.2.0:** [The lifecycle test](tests/lifecycle.sh) compacted 10,010 synthetic terminal attempts to 5,000, reducing the journal from 3,714,956 to 213,668 bytes. Median warm launches on Linux x86-64 (nine each): **2.019 ms** for a disabled daemon with a 1 ms lifetime, **0.779 ms** for `status`, **0.717 ms** for `logs`. Large previews and unresolved attempts add work.

The original **v0.1.0** benchmark below includes creating the store and syncing each transition for a manual run.

<img src="docs/media/bench.svg" width="920" alt="Ritual used less idle memory and started faster than the Python poller. Manual runs, scheduled dispatch and recovery took longer. Exact measurements follow.">

<details>
<summary>Exact results, host and method</summary>

| Time in ms · median / p95 | Ritual | Synthetic Python |
|---|---:|---:|
| Start and print `--version` | 0.217 / 0.442 | 15.416 / 16.174 |
| `validate` | 0.221 / 0.278 | 15.329 / 16.235 |
| Manual `/bin/true` | 113.415 / 115.075 | 15.628 / 16.274 |
| Scheduled start minus intended time | 31.000 / 36.000 | 5.500 / 10.000 |
| Recover 1,000 attempts | 37.468 / 38.671 | 29.692 / 31.228 |

| Resource | Ritual | Synthetic Python |
|---|---:|---:|
| Idle RSS / PSS (KiB) | 3,136 / 1,037 | 13,064 / 6,083 |
| Idle CPU slices in 2 s | 20 | 20 |
| Voluntary / involuntary switches in 2 s | 20 / 0 | 20 / 0 |
| Recovery throughput (attempts/s) | 26,689 | 33,679 |

2026-12-29, 04:39 PST · Ryzen 9 9900X · Linux `7.3.11-2-omarchy` x86_64 · Python 3.14.10 · Blood 0.0.26 release · initial one-minute load 3.74. Timing windows start below 4.8 load.

- 21 launches per CLI operation with warm filesystem caches. The synthetic poller includes interpreter startup and skips durable claims. These results say nothing about native cron or systemd performance.
- 20 scheduled starts, 251 ms apart, with 10 ms ticks. An idle daemon at 100 ms ticks used 10 CPU slices/s. Supervising a quiet child used 951/s. Slices are a wakeup proxy.
- Recovery includes a durable `Unknown` write. Ritual also repairs a torn tail. Over three batches of 11 launches, samples spanned **36.520–38.671 ms** and **27.606–32.170 ms**, respectively. Sync latency varies. The earlier benchmark used a different recovery path and showed the opposite ordering.

[Reproduction, storage comparison and measurement limits](docs/phase2-store-and-bench.md#reproduction)

</details>

## Try it

Use Linux x86-64, Blood **0.0.26**, `/bin/kill` and installed IANA zoneinfo. Run these commands from the checkout root. This test setup needs writable `/mnt/data` directories, `ionice`, `nice` and Python 3 for the process tests. The first package fetch may need network access.

```sh
B="$HOME/.blood/versions/0.0.26-linux-x86_64/blood"
export TMPDIR=/mnt/data/tmp XDG_CACHE_HOME=/mnt/data/cache/blood-ritual
export BLOOD_PKG_CACHE="$XDG_CACHE_HOME/pkgs" BLOOD_JOBS=2
mkdir -p "$TMPDIR" "$BLOOD_PKG_CACHE" /mnt/data/build/blood-ritual
R=/mnt/data/build/blood-ritual/ritual
"$B" pkg fetch
ionice -c3 nice -n 19 "$B" check
ionice -c3 nice -n 19 "$B" lint
ionice -c3 nice -n 19 "$B" test
ionice -c3 nice -n 19 "$B" build ritual.main --release -o "$R"
tests/lifecycle.sh
```

### Plan without executing

```sh
"$R" validate examples/demo-jobs.json
"$R" next examples/dst-fall-back.json --from 2026-11-01T00:00:00Z --count 2
```

```text
valid: 2 job(s)
INTENDED UTC	OCCURRENCE	OUTCOME
2026-11-01T05:30:00Z	nightly@r1@1793511000000	Scheduled
2026-11-01T06:30:00Z	nightly@r1@1793514600000	Scheduled
```

Both rows mean **01:30 in New York**. The [job](examples/dst-fall-back.json) requests both sides of the fold. Each UTC instant has its own key.

```sh
"$R" simulate examples/demo-jobs.json --from 0 --to 2000 --step-ms 1000 --run-duration-ms 2500
```

```text
INTENDED UTC	OCCURRENCE	OUTCOME	WALL UTC	MONO MS
1970-01-01T00:00:00Z	heartbeat@r1@0	Claimed	1970-01-01T00:00:00Z	0
1970-01-01T00:00:01Z	heartbeat@r1@1000	Queued	1970-01-01T00:00:01Z	1000
1970-01-01T00:00:02Z	announce@r2@2000	Claimed	1970-01-01T00:00:02Z	2000
1970-01-01T00:00:02Z	heartbeat@r1@2000	DroppedQueueFull	1970-01-01T00:00:02Z	2000
```

The first heartbeat still runs at 2,000 ms. The second fills its one waiting slot. The simulator drops the third.

### Run and inspect

Read the [demo jobs](examples/demo-jobs.json) first. `run` and `daemon` execute `echo`. Each example below uses the same fresh directory. These are outputs from one run; timestamps, attempt counts and watermarks depend on when you start.

```sh
D=$(mktemp -d)
"$R" run examples/demo-jobs.json --job heartbeat --state-dir "$D"
```

```text
#1	heartbeat@r1@1798548092965	Succeeded	exit=0
  stdout: "tick\n"
```

```sh
"$R" daemon examples/demo-jobs.json --state-dir "$D" --tick-ms 100 --for-ms 1500 \
    --max-concurrent 8 --retain-attempts 5000
```

```text
Store v1: idle
Attempts: {"Claimed":0,"Running":0,"Succeeded":3,"Failed":0,"TimedOut":0,"Cancelled":0,"Unknown":0}
Watermarks: {"heartbeat@r1":1798548094044,"announce@r2":1798548093096}
```

```sh
"$R" status --state-dir "$D" --json
"$R" logs --state-dir "$D" --job announce --limit 1
```

```text
{"schema":1,"writer_active":false,"writer_pid":null,"watermarks":{"heartbeat@r1":1798548094044,"announce@r2":1798548093096},"counts":{"Claimed":0,"Running":0,"Succeeded":3,"Failed":0,"TimedOut":0,"Cancelled":0,"Unknown":0}}
#2	announce@r2@2000	Succeeded	exit=0
  stdout: "hello\n"
```

`announce` was due at epoch millisecond 2,000. `Latest` selects that past one-shot on registration. Its key keeps the intended time even though the daemon started years later.

## Architecture

Only the two writer commands can reach the child process.

```text
                 JSON spec
                     |
               validate + plan <--- cron + zoneinfo
                     |
         +-----------+------------+
         |                        |
    next / simulate          daemon / run
         |                        |
    predicted events       commit Claimed
                                  |
                           spawn + supervise
                                  |
                           commit outcome
                                  |
    status / logs <------- journal + commit
```

| Module | Responsibility | Capabilities |
|---|---|---|
| [cron](src/cron.blood) | Parse five fields and macros; match dates | Pure |
| [tz](src/tz.blood) | Load zones and resolve civil time | Fs for zone data |
| [schedule](src/schedule.blood) | Find slots and cache UTC days | Pure |
| [occurrence](src/occurrence.blood) | Build identities and event types | Pure |
| [spec](src/spec.blood), [env](src/env.blood) | Decode strict JSON, validate inputs and compile plans | Fs for zones and private files |
| [engine](src/engine.blood) | Apply catch-up, overlap and queue rules | Pure ticks; Clock for `now` |
| [store](src/store.blood), [compact](src/compact.blood) | Lock, commit, rotate, replay and repair | Fs, Process, Clock |
| [runner](src/runner.blood) | Start a group, drain pipes, enforce deadlines | Process, Env, Signals, Clock, Fs |
| [daemon](src/daemon.blood) | Own the store, poll children, reload and dispatch | Clock, Signals, Fs, Process, Env, Stdio |
| [cli](src/cli.blood) | Parse options and drive predictions | Clock for default start |
| [main](src/main.blood) | Route commands, format text or JSON, return exit codes | Stdio and command capabilities |

## Contracts & Trust Boundaries

- **Identity.** `OccurrenceId` combines job ID, schedule revision and intended UTC milliseconds: `nightly@r1@1793511000000`. Increment `revision` when you change a schedule. A manual run uses the current millisecond and leaves the schedule cursor alone.
- **Civil time.** `dst_gap` defaults to `Skip`. `ShiftForward` moves 02:30 to 03:30 in a one-hour gap. `dst_fold` selects `First` (default), `Second` or `Both`. A real match takes priority over a shifted collision.
- **Crash recovery.** A crash after spawn can leave `Claimed` or `Running`. The next writer records `Unknown` and never silently replays that key. A child may survive. Check external effects before any manual retry.
- **Storage.** Use a trusted parent on a local filesystem with locks, atomic rename and sync. Ritual creates a private `0700` directory and `0600` files. It rejects a symlink at the directory leaf and uses `O_NOFOLLOW` for the lock, journal and commit marker. One writer per store. `status` and `logs` probe activity, release the probe immediately and read committed state without recovery.
- **Execution.** Supply trusted `argv`, preferably with an absolute executable. There is no implicit shell. The child gets null stdin and the specified `cwd` or caller's directory. Environment precedence, lowest first: host `env_allowlist`, `env_file` in order, static `env`. Jobs using files or static values suppress both child previews. Other jobs retain up to 4,096 bytes per stream.
- **Shutdown.** `timeout_ms` defaults to 60,000. SIGINT and SIGTERM cancel all active jobs. Ritual sends SIGTERM to each process group, then SIGKILL after its `kill_grace_ms` (default 150) if the leader is still running. Wrappers should `exec` the target. Group cleanup kills remaining descendants; detached processes can escape. Permission denial can delay exit.
- **Upgrades.** Stop writers and back up the whole state directory before upgrading. v0.2.0 can read v0.1.0 stores. Older binaries cannot replay the new scheduled claims or packed snapshots.

[Job fields and scheduling rules](docs/usability.md) · [Crash cases and backups](docs/phase2-store-and-bench.md) · [Design goals](docs/design.md)

## What works

| Today | Evidence |
|---|---|
| One host, one user, isolated Linux x86-64 runs | 47 Blood tests and a release build |
| Cron, intervals, one-shots and clock changes | [Calendar cases](src/schedule_tests.blood), [simulation properties](src/engine_tests.blood) and [dispatch regressions](src/dispatch_tests.blood) |
| Private state and inspection during execution | [Store tests](src/store_tests.blood) and [process lifecycle](tests/lifecycle.sh) |
| Signal-aware shutdown and restart | SIGINT and SIGTERM recorded `Cancelled`; SIGKILL recovered as `Unknown`. No replay in any case. |

## What doesn't (yet)

| Limit | Consequence |
|---|---|
| Saturated slots | Deferred `Skip` runs can expire past `misfire_grace_ms`. Queues are in memory; restart applies catch-up from the committed watermark. |
| Retention | The terminal count can exceed the target by 1,000 between rotations. `Unknown` attempts and revision watermarks have no expiry. |
| External side effects | No exactly-once guarantee or automatic retry of uncertain work. |
| Deployment | No production cron/systemd migration, service installer, RPC/MCP endpoint or cross-host coordination. Other platforms remain unverified. |

[Security reporting](SECURITY.md) · [MIT license](LICENSE)
