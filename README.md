<div align="center">

<img src="docs/media/hero.svg" width="100%" alt="Blood Ritual. A durable job scheduler in pure Blood 0.0.28. Every run is claimed on disk before it starts. Zero FFI. Version 0.2.1 has concurrent supervision, SIGHUP live reload and bounded journal compaction. The CLI starts in 0.45 ms, the idle daemon uses 1.2 MiB PSS with 17 jobs, and the executable is 1.0 MB.">

<a href="https://github.com/shuv1337/blood-ritual/releases/tag/v0.2.1"><img alt="Ritual v0.2.1" src="https://img.shields.io/badge/ritual-v0.2.1-e11d38?style=flat-square&amp;labelColor=0a0809"></a> <img alt="Blood 0.0.28" src="https://img.shields.io/badge/blood-0.0.28-e11d38?style=flat-square&amp;labelColor=0a0809"> <img alt="Pure Blood · Zero FFI" src="https://img.shields.io/badge/Pure%20Blood-Zero%20FFI-e11d38?style=flat-square&amp;labelColor=0a0809"> <img alt="48 tests" src="https://img.shields.io/badge/tests-48-e11d38?style=flat-square&amp;labelColor=0a0809"><br>
<img alt="1.0 MB binary" src="https://img.shields.io/badge/binary-1.0%20MB-e11d38?style=flat-square&amp;labelColor=0a0809"> <img alt="1.2 MiB idle PSS" src="https://img.shields.io/badge/idle%20PSS-1.2%20MiB-e11d38?style=flat-square&amp;labelColor=0a0809"> <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-e11d38?style=flat-square&amp;labelColor=0a0809"></a>

[What you get](#what-you-get) · [Numbers](#numbers) · [Architecture](#architecture) · [Contracts](#contracts--trust-boundaries) · [Try it](#try-it) · [What works](#what-works) · [What doesn't](#what-doesnt-yet)

</div>

**Claim the run. Start the job. Remember what happened.** Blood Ritual schedules jobs for one user on one Linux host. It is written in [Blood](https://blood-lang.org).

> [!IMPORTANT]
> **Use disposable jobs and private local state.** Keep production cron jobs and systemd timers in place. Ritual runs commands with your permissions.

## What you get

- **A record that survives a crash.** Ritual syncs each claim to disk before it starts the process. If a crash hides the result, the next writer records `Unknown` and leaves the retry to you.
- **A look at the schedule first.** `next` lists upcoming runs, including both 1:30 a.m. runs when the clocks fall back. `simulate` plays out clock jumps, missed runs and full queues without starting anything.
- **Slow jobs that don't block the rest.** The daemon supervises up to eight children by default. Each job can skip overlaps, queue them or run them in parallel.
- **Changes without a restart.** Send SIGHUP to load a new spec. If it is invalid, the old plan stays in use.
- **Private inputs, bounded history.** Ritual reads private environment files at each dispatch. By default it keeps the newest 5,000 finished attempts, plus everything unresolved.
- **One executable.** About 1 MB. Every command accepts `--json`.

## Numbers

The startup and memory figures above and the results below come from the published Linux build compiled with Blood 0.0.26. The current source pins Blood 0.0.28.

<img src="docs/media/bench.svg" width="100%" alt="Ritual v0.2.1 medians against a Python reference with matched durability. CLI startup (version) 19.0 times faster. strict validate (1 job) 53.6 times faster. 1,000 IANA DST events 34.7 times faster. idle memory (PSS, 17 jobs) 9.4 times lighter. compacted status (10k to 5k) 39.6 times faster. compacted logs (10k to 5k) 41.5 times faster. durable run (initialized) 1.5 times faster. recover 1,000 attempts 1.8 times faster. Exact values follow in the README.">

Both sides do the same work. The Python reference reads the same specs, takes the same lock and syncs the same three records to disk for each run. Ritual starts in under half a millisecond. Durable runs are closer because disk syncs take most of the time.

<details>
<summary><b>Exact results, host and method</b></summary>

<br>

| Time in ms, median / p95 | Ritual | Python 3.14.10 | Node.js v26.15.1 | Ritual vs Python |
|---|---:|---:|---:|---:|
| Start and print `--version` | **0.450** / 0.537 | 8.555 / 9.171 | 17.069 / 18.795 | **19.0× faster** |
| Strict `validate`, one job | **0.563** / 0.706 | 30.162 / 36.662 | 26.146 / 30.390 | **53.6× faster** |
| `next`, 1,000 DST-aware events | **0.953** / 1.042 | 33.093 / 34.314 | — | **34.7× faster** |
| `status`, compacted store | **1.289** / 1.443 | 51.077 / 56.905 | — | **39.6× faster** |
| `logs`, compacted store, 20 results | **1.195** / 1.417 | 49.623 / 54.237 | — | **41.5× faster** |
| Durable run, initialized store | **75.799** / 76.905 | 114.947 / 118.099 | — | **1.5× faster** |
| Durable run, fresh store | **117.405** / 118.325 | 156.604 / 162.826 | — | **1.3× faster** |
| Recover 1,000 attempts | **64.058** / 69.722 | 115.347 / 127.797 | — | **1.8× faster** |

| Concurrent dispatch in ms, four jobs due at once | Ritual | Python |
|---|---:|---:|
| Start delay, median / p95 | **140** / 260 | 149.5 / 260 |
| Start delay, worst of 60 | **371** | 438 |
| Spread within a burst, median / p95 | **202** / 324 | 203 / 389 |

| Resource | Ritual | Python | Node.js |
|---|---:|---:|---:|
| Idle PSS / RSS with 17 jobs (KiB) | **1,190** / 3,288 | 11,194 / 19,228 | — |
| Idle CPU slices in 2 s | 20 | 21 | — |
| Executable (bytes) | 1,019,824 | 14,424 | 65,848,288 |
| Executable plus shared libraries (bytes) | **3,498,048** | 10,142,264 | 123,722,832 |
| Python standard library, counted separately (bytes) | — | 69,146,380 | — |

- **Dispatch is close, and bursts are slow.** One writer records every start, so jobs due together wait for each other's disk syncs. The worst start came 371 ms late. The 100 ms tick doesn't cap that delay.
- **The download is the build measured here.** The [v0.2.1 release](https://github.com/shuv1337/blood-ritual/releases/tag/v0.2.1) wakes at job deadlines. Its `--version` prints `0.2.0` because the version string was updated after the tag. The [v0.2.0 release](https://github.com/shuv1337/blood-ritual/releases/tag/v0.2.0) wakes on a fixed tick. In the same dispatch test, its median start delay was 184 ms and its worst was 360 ms.
- **The reference is a test program.** It covers only the paths measured here. These results don't rank cron or systemd.
- **Compaction works.** Going from 10,000 to 5,000 finished attempts cut the journal from 10,447,045 to 315,449 bytes. Both `status` and `logs` rows read that same file.

2026-12-29, 14:32 PST. Ryzen 9 9900X, Linux `7.3.11-2-omarchy` x86_64, ext4 on NVMe, Blood 0.0.26 release build. CLI and durable-run rows use 21 launches, recovery uses 11, and idle memory uses three daemons. Filesystem caches were warm. Each of the 445 timed windows started with one-minute load below 4.8.

[Raw samples and hashes](docs/bench/v0.2.0-linux-x86_64.json) · [Method, limits and v0.1.0 results](docs/phase2-store-and-bench.md#matched-workloads)

</details>

## Architecture

Only `run` and `daemon` can start a job. Both must commit a claim first.

```text
                 ┌──────────────────┐
                 │    JSON spec     │
                 └────────┬─────────┘
                 ┌────────▼─────────┐
                 │ validate + plan  │◄── cron + zoneinfo
                 └────────┬─────────┘
          ┌───────────────┴──────────────┐
 ┌────────▼─────────┐           ┌────────▼─────────┐
 │ next / simulate  │           │   run / daemon   │◄── SIGHUP (daemon)
 └────────┬─────────┘           └────────┬─────────┘
          ▼                     ┌────────▼─────────┐
   predicted events             │  commit Claimed  ├───┐
   nothing starts               └────────┬─────────┘   │
                                ┌────────▼─────────┐   │
                                │ spawn, supervise │   │
                                └────────┬─────────┘   │
                                ┌────────▼─────────┐   │
                                │  commit outcome  ├───┤
                                └──────────────────┘   │
 ┌──────────────────┐           ┌──────────────────┐   │
 │  status / logs   │◄──────────┤ journal + commit │◄──┘
 └──────────────────┘           └──────────────────┘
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

| Contract | What Ritual does | What you must do |
|---|---|---|
| **Identity** | Names each run by job ID, revision and intended UTC milliseconds: `nightly@r1@1793511000000`. A manual run uses the current millisecond and leaves the schedule cursor alone. | Increment `revision` when you change a schedule. |
| **Civil time** | `dst_gap` defaults to `Skip`. `ShiftForward` moves 02:30 to 03:30 in a one-hour gap. `dst_fold` takes `First` (default), `Second` or `Both`. A real match beats a shifted one. | Choose gap and fold rules for local-time jobs. |
| **Crash recovery** | Turns an interrupted `Claimed` or `Running` into `Unknown`. Never silently replays that key. | Check external effects before a retry. The child may have survived. |
| **Storage** | Creates a `0700` directory and `0600` files. Rejects a symlink at the directory leaf and opens the lock, journal and commit marker with `O_NOFOLLOW`. Allows one writer per store. | Use a trusted parent on a local filesystem with locks, atomic rename and sync. |
| **Execution** | Runs `argv` with null stdin and no implicit shell. Uses the job's `cwd` or the caller's directory. | Supply trusted commands, preferably with absolute paths. |
| **Environment** | Starts empty. Applies `env_allowlist`, then `env_file` in order, then `env`. Later values win. | Keep files private (`0600` or `0400`). Keep secrets out of `argv` and the spec. |
| **Output** | Keeps up to 4,096 bytes per stream. Keeps none for jobs with files or static values. | Keep secrets out of the output of other jobs. |
| **Shutdown** | Cancels active jobs on SIGINT or SIGTERM. Each job also has a `timeout_ms` (default 60,000). Ritual sends SIGTERM to the process group, then SIGKILL after `kill_grace_ms` (default 150) if the leader is still running. | Have wrappers `exec` the target. Detached processes can escape, and permission denial can delay exit. |
| **Upgrades** | v0.2.0 reads v0.1.0 stores. Older binaries cannot replay the new claims or packed snapshots. | Stop writers and back up the whole state directory first. |

`status` and `logs` probe for an active writer, release the probe at once and read committed state. They never trigger recovery.

[Job fields and scheduling rules](docs/usability.md) · [Crash cases and backups](docs/phase2-store-and-bench.md) · [Design goals](docs/design.md)

## Try it

You need Linux x86-64, `/bin/kill` and IANA zoneinfo.

```sh
V=blood-ritual-v0.2.1-linux-x86_64
curl -fsSLO "https://github.com/shuv1337/blood-ritual/releases/download/v0.2.1/{$V.tar.gz,SHA256SUMS}"
sha256sum -c SHA256SUMS && tar xzf "$V.tar.gz" && cd "$V"
```

### Plan. Nothing starts.

```sh
./ritual validate examples/demo-jobs.json
./ritual next examples/dst-fall-back.json --from 2026-11-01T00:00:00Z --count 2
```

```text
valid: 2 job(s)
INTENDED UTC	OCCURRENCE	OUTCOME
2026-11-01T05:30:00Z	nightly@r1@1793511000000	Scheduled
2026-11-01T06:30:00Z	nightly@r1@1793514600000	Scheduled
```

Both rows mean **01:30 in New York**. The [job](examples/dst-fall-back.json) asks for both sides of the fold, and each gets its own key.

```sh
./ritual simulate examples/demo-jobs.json --from 0 --to 2000 --step-ms 1000 --run-duration-ms 2500
```

```text
INTENDED UTC	OCCURRENCE	OUTCOME	WALL UTC	MONO MS
1970-01-01T00:00:00Z	heartbeat@r1@0	Claimed	1970-01-01T00:00:00Z	0
1970-01-01T00:00:01Z	heartbeat@r1@1000	Queued	1970-01-01T00:00:01Z	1000
1970-01-01T00:00:02Z	announce@r2@2000	Claimed	1970-01-01T00:00:02Z	2000
1970-01-01T00:00:02Z	heartbeat@r1@2000	DroppedQueueFull	1970-01-01T00:00:02Z	2000
```

The first heartbeat is still running at 2,000 ms. The second fills the one waiting slot, so the third is dropped.

### Run. Then ask what happened.

Read the [demo jobs](examples/demo-jobs.json) first. `run` and `daemon` execute `echo`.

```sh
D=$(mktemp -d)
./ritual run examples/demo-jobs.json --job heartbeat --state-dir "$D"
./ritual daemon examples/demo-jobs.json --state-dir "$D" --tick-ms 100 --for-ms 1500
./ritual status --state-dir "$D"
./ritual logs --state-dir "$D" --job announce --limit 1
```

The last command prints this. Your attempt number may differ.

```text
#2	announce@r2@2000	Succeeded	exit=0
  stdout: "hello\n"
```

`announce` was due at epoch millisecond 2,000. Its `Latest` policy runs a missed one-shot at registration. The key keeps the original time.

### Give it a private file. Reload it live.

```sh
(umask 077; echo 'GREETING=hello' > ritual.env)
cat > env-job.json <<'EOF'
{
  "id": "env-demo",
  "revision": 1,
  "schedule": { "type": "Interval", "every_ms": 1000 },
  "argv": ["/bin/sh", "-c", "test -n \"$GREETING\""],
  "env_file": "ritual.env"
}
EOF
./ritual validate env-job.json

D=$(mktemp -d)
./ritual daemon env-job.json --state-dir "$D" & P=$!
sleep 3
kill -HUP "$P"     # read and validate the spec again
sleep 2
kill -TERM "$P"    # cancel active jobs and stop
wait "$P"
./ritual logs --state-dir "$D" --limit 2
```

The log shows state and exit codes but no output preview, because this job reads a private file.

<details>
<summary><b>Build and test from source</b></summary>

<br>

You need Blood **0.0.28**, `ionice`, `nice` and Python 3. This test setup needs writable `/mnt/data` directories. The first package fetch may need network access. Run from the checkout root.

```sh
blood toolchain install 0.0.28
B="$HOME/.blood/toolchains/v0.0.28/blood"
export TMPDIR=/mnt/data/tmp XDG_CACHE_HOME=/mnt/data/cache/blood-ritual
export BLOOD_PKG_CACHE="$XDG_CACHE_HOME/pkgs" BLOOD_JOBS=2
mkdir -p "$TMPDIR" "$BLOOD_PKG_CACHE" /mnt/data/build/blood-ritual
R=/mnt/data/build/blood-ritual/ritual
"$B" pkg fetch
ionice -c3 nice -n 19 "$B" check
ionice -c3 nice -n 19 "$B" lint
ionice -c3 nice -n 19 "$B" test
ionice -c3 nice -n 19 "$B" build ritual.main --release -o "$R"
RITUAL_BIN="$R" tests/lifecycle.sh
```

</details>

## What works

| Today | Evidence |
|---|---|
| One host, one user, isolated Linux x86-64 runs | 48 Blood tests and a release build |
| Cron, intervals, one-shots and clock changes | [Calendar cases](src/schedule_tests.blood), [simulation properties](src/engine_tests.blood) and [dispatch regressions](src/dispatch_tests.blood) |
| Private state and inspection during execution | [Store tests](src/store_tests.blood) and [process lifecycle](tests/lifecycle.sh) |
| Signal-aware shutdown and restart | SIGINT and SIGTERM recorded `Cancelled`; SIGKILL recovered as `Unknown`. No replay in any case. |

## What doesn't (yet)

| Limit | Consequence |
|---|---|
| Saturated slots | Deferred `Skip` runs can expire past `misfire_grace_ms`. Queues are in memory; restart applies catch-up from the committed watermark. |
| Retention | The finished count can exceed the target by 1,000 between rotations. `Unknown` attempts and revision watermarks never expire. |
| External side effects | No exactly-once guarantee or automatic retry of uncertain work. |
| Deployment | No production cron or systemd migration, service installer, RPC/MCP endpoint or cross-host coordination. Other platforms remain unverified. |

[Security reporting](SECURITY.md) · [MIT license](LICENSE)
