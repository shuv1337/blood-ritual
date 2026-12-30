# Phase 2: durable runs on one host

## What survives a crash

Use a private local directory with a filesystem that honors file locks, atomic rename and sync. Ritual creates the final directory with mode `0700` and its files with `0600` (subject to umask). The parent must exist and be trusted. The final directory component must be a directory, even with trailing slashes. Opens of `daemon.lock`, `journal` and `commit` refuse final-component symlinks.

`run` and `daemon` hold a nonblocking exclusive lock on `daemon.lock`. Only the lock holder writes its PID, removes stale `.commit.blood-tmp-*` and `.journal.blood-tmp-*` files and performs recovery. A stale PID never authorizes a signal or prevents takeover. `status` and `logs` open the lock file read-only and immediately release a successful nonblocking shared probe. Writer activity and PID are advisory. Queries then read the committed journal prefix plus the marker's own final frame, even if another writer has since appended. An interrupted attempt can still appear as `Running` with an idle store until the next writer opens it.

`journal` starts with `ritual-journal-v1`. Each line contains a CRC32, absolute byte offset and one JSON transition or watermark. CRC covers the offset and JSON. The writer appends at the committed end, calls `Fs.sync(.Stable)`, then publishes the last frame to `commit` with `std.sys.write_text` (`Fs.write`: synced sibling file, atomic rename, parent directory sync). Only after success may the in-memory index advance or a claimed job spawn. A failed publish stops the writer; reopen to learn the outcome.

| Interruption | Next exclusive open |
| --- | --- |
| Bytes written beyond `commit` | Ignore and truncate the uncommitted suffix, even invalid UTF-8. |
| Last committed journal line damaged or cut short | Restore it from `commit`. Earlier frame damage, invalid marker or unsupported schema fails closed. |
| `Claimed` published, before PID recorded | Append `Unknown`. The child may have started. |
| `Running` published, before terminal record | Append `Unknown`, preserving the recorded PID. A surviving child may still act. |
| Terminal record published, cursor still old | Re-evaluate the window; the occurrence index rejects a duplicate. |

`job_id@r<revision>@<intended_utc_ms>` is the unique claim key. The attempt ID is the one-based claim number. Registration persists an initial cursor for each enabled revision before dispatch. The daemon samples the wall clock per job and checks `Skip` lateness again at dispatch. It advances an in-memory cursor on empty ticks and writes a watermark after processing candidates. A restart may rescan empty time. Intervals jump to the relevant suffix. Calendar catch-up searches UTC days backward until it finds enough real matches, then dispatches oldest first. The daemon retains at most 100,000 candidates per job per tick, even with a larger `Bounded` setting. Simulation still rejects reports above 100,000 records.

### v0.2.0 rotation

Stop writers and copy the complete store before upgrading. The original journal is generation zero. Scheduled claims now include the watermark through that occurrence in the same frame. A manual claim leaves it unchanged. This protects a scheduled occurrence if a crash interrupts the rest of a scan and later compaction removes its terminal row.

Rotation packs a versioned snapshot of retained attempts and all watermarks using Blood's positional `bind.Pack` codec. The writer syncs a private temporary file, renames it to the inactive name (`journal.next` or `journal`), syncs the directory, then durably replaces `commit`. Its v2 envelope checksums the generation, prefix length, prefix checksum and latest suffix frame. The suffix uses the original frame format with absolute offsets. Field order and enum order are part of the packed format.

Before the marker switch, recovery selects the old journal. After it, recovery selects the new journal even if the old file still exists. Readers pin an open descriptor and confirm the generation across open. The writer removes the old name after publication. Back up the marker and all journal files together. The v0.1.0 binary cannot read the new records.

## Storage choice

Both candidates passed a recovery check on Blood 0.0.26 (`5e39bf1d`). We chose the **framed journal** for the small binary and narrow single-writer contract.

- A disposable release probe linked `.Blood` `bsqlite` directly. `Database.open_rw`, `PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL`, a table with integer primary key and text state, 1,000 inserts in one committed transaction, then an uncommitted insert and `Process.exit(0)` before close. Reopening with `open_rw` and `write_tsv("select count(*) from attempts", false, 1)` returned 1,000 with no damage, seven extra WAL bytes, and an extra invalid 4,120-byte frame. The initial WAL was 41,232 bytes. Across 11 fresh databases with seven extra bytes, process start through count and close took **27.083 ms median** (load 4.51). Probe executable: **5,128,152 bytes**. The package provides transaction rollback, typed binds, indexes and checksummed WAL recovery. It also brings catalog admission, WAL/checkpoint and sidecar management; default main-file creation is `0644` before umask.
- The journal needs one append, a synced last-frame copy and an in-memory key set. The store tests cut eight bytes from a committed claim, overwrite a final line, append binary garbage and damage an interior record. The process test kills a writer after spawn and appends a torn tail. Only the final frame is redundant. Recovery timings below include three transitions per completed job, a torn tail and a durable `Unknown` update; the SQLite probe only counted rows. The two workloads do not establish a database speed ranking.

Revisit `bsqlite` for indexed history, compaction or multiple writers. No project FFI symbols, native glue or extra package dependencies were needed. Blood's `Fs` exposes mode-aware opens, locks, positional writes, truncate and sync; `Process`, `Signals` and `Clock` cover process control and monotonic waits.

## Runner boundary

`argv_command` plus `spawn_io` starts a child in its own process group. `Command.env = .Some(entries)` replaces inheritance even when empty. Captured pipes alternate zero-timeout reads, retaining at most 4,096 bytes each and discarding overflow while continuing to drain. Malformed UTF-8 becomes replacement characters, with the resulting text capped at a character boundary. Output is job-controlled. Ritual never logs the environment or command line as metadata.

`Clock.wall` determines due slots. `Clock.now` drives tick deadlines and timeouts. The daemon waits until the nearest known wall-clock occurrence, the next periodic tick, a signal or shutdown, whichever comes first. A deadline scan starts a new periodic wait, so the old tick grid does not cause a second immediate wake. The periodic tick still bounds wall-clock rechecks and remains the default misfire grace. Saturated schedules retry on retirement or a tick; they do not arm an already-passed deadline. Active children still get a fixed pipe-read budget and waits of at most 2 ms. Jobs with `env` or `env_file` entries suppress output previews.

Timeout, shutdown or expiry sends SIGTERM to the process group, then SIGKILL if still alive after `kill_grace_ms` (default 150 ms). Blood 0.0.28 limits `Process.kill` to positive PIDs, so Ritual uses `/bin/kill` with literal arguments and an empty environment for group delivery. If that fails it signals the leader and relies on group cleanup. On EPERM, Ritual keeps supervising until exit and records the denial with the final result. This can delay shutdown indefinitely.

Use `exec` in wrappers: the owned `IoChild` is aborted on scope exit to reap on errors and kill remaining group members. Detached descendants can escape. Blocking filesystem calls, spawn and OS scheduling can extend a deadline. A hard daemon death cannot guarantee termination of its children or exactly-once external effects.

## Reproduction

For a new run, follow **Build and test from source** under [Try it](../README.md#try-it) with Blood 0.0.28. The measurements below used Blood 0.0.26. On Linux with Python 3, IANA zoneinfo and util-linux (`findmnt`; `lsblk` for storage metadata):

```sh
tests/lifecycle.sh
bench/run-bench.sh > results.json
```

Both scripts accept `RITUAL_BIN` to override the default release executable. The benchmark records the Blood version from `package.blood`. If the selected binary was built with a different compiler, set `RITUAL_BLOOD_VERSION` to that version.

The harness waits for one-minute load below 4.8 before each timed window. It uses a private `/mnt/data/tmp/blood-ritual-bench-*` directory and its own disposable processes. To include the fixed-tick control, set `RITUAL_BASELINE` to the release executable from tag `v0.2.0` (`948970d`). To repeat the historical manual-run workload with the durable comparator on the same filesystem, set `RITUAL_V010` to the executable from tag `v0.1.0` (`53d3f4e`). The harness records hashes of the supplied artifacts. `strace` enables a separate syscall profile. Node, when installed, adds launch and validation measurements.

### Matched workloads

- **Fresh CLI process, warm filesystem.** Launches include interpreter startup where applicable, argument parsing, output serialization and exit. Run `--version` and strict validation of the same one-job JSON schema, named and stepped cron fields, and `America/Los_Angeles` zone. Before timing, each CLI must accept the same fixture and reject all eight malformed or invalid variants. Python uses system `zoneinfo`; Node uses its built-in `Intl` timezone data. The references cover the exercised schema, not Ritual's environment-file and other deployment features.
- **DST throughput.** Each process calculates and outputs the same 1,000 JSON events from January 1, 2026 UTC for `30 1-2 * JAN-DEC/1 *`, with `Skip` for gaps and `Both` for folds. The harness compares every row and independently checks the skipped spring slot and the two fall 01:30 slots. Matches/s divides 1,000 by median end-to-end time; it includes startup, validation and JSON, so it is not an isolated engine microbenchmark.
- **Idle daemon.** Each manages the same nine cron jobs in nine zones, six repeating intervals and two one-shots, all enabled with no occurrence due in the measurement window. The harness waits for durable registration of all 17, lets the processes settle for 500 ms, samples RSS and PSS from `smaps_rollup`, and measures context switches and CPU slices over two seconds. CPU slices are a wakeup proxy. There are three independent daemon measurements per implementation.
- **Compacted reads.** Seed 10,000 successful synthetic attempts, with three journal frames each, then compact with Ritual to 5,000. Both CLIs read the exact same packed snapshot and verify its envelope and checksum before returning the full status or the same 20 recent logs. Compaction and fixture creation are outside timing.
- **Durable manual run and recovery.** Both CLIs use a private directory, an exclusive writer lock and the same checksummed v1 frames. For each claim, `Running` PID, and terminal record they sync the journal, sync a sibling marker, atomically rename it over `commit`, and sync the directory. Both spawn the same `/bin/true` with null stdin, captured pipes and a new process group. Measure a fresh store and an already-initialized empty store separately. The traced profile is separate from elapsed timings. Recovery starts from the same 1,000-attempt fixture: 998 completed, one `Claimed`, one `Running`, and a damaged last journal frame plus an uncommitted tail. Each writer restores the committed frame, truncates and syncs, then durably publishes two `Unknown` outcomes. A separate SIGKILL check for each implementation verifies PID and occurrence preservation, tail repair and no replay of an observable child side effect. A process crash does not test power-loss behavior.
- **Concurrent dispatch.** Four jobs share each due time in five bursts, 1,103 ms apart, with a four-child cap and 100 ms ticks. Each child runs `/bin/sleep 0.30`. The last burst has room to finish before the daemon deadline. Three fresh daemons per implementation give 60 starts and 15 bursts. Start latency is recorded just after spawn minus intended UTC time, so it includes the durable claim and any waiting behind sibling writes. Burst spread is last minus first start at a shared due instant; jitter is also reported as population standard deviation. The fixed-tick Ritual binary uses the same durable store protocol and workload.
- **Footprint.** Executable and resolved ELF library sizes use on-disk byte lengths (`ldd`, unique paths, excluding the virtual DSO). The Python standard library is counted separately from the ELF closure and excludes installed third-party packages. Ritual needs no application runtime or package installation; the Linux build links libc and its loader and uses system zoneinfo and `/bin/kill` for process-group signals.

There are 21 independent launches per CLI measurement and 11 per recovery measurement. CLI and dispatch implementation order alternates. The JSON includes raw samples, nearest-rank p95, range and population standard deviation. The Python daemon and journal writer implement the measured scheduling and durability paths; their coverage does not make them a production alternative. These results do not rank native cron or systemd.

## v0.2.0 measurements

2026-12-29, 14:32 PST · AMD Ryzen 9 9900X · Linux `7.3.11-2-omarchy` x86-64 · ext4 on NVMe · tzdata 2026f · Blood 0.0.26 · Python 3.14.10 · Node v26.15.1. One-minute load was 4.357 at preflight and at most 4.780 at the start of any of 445 timed windows. [Raw samples and artifact hashes](bench/v0.2.0-linux-x86_64.json).

| Elapsed ms (median / p95) | Ritual | Python | Node |
| --- | ---: | ---: | ---: |
| Fresh `--version` | 0.450 / 0.537 | 8.555 / 9.171 | 17.069 / 18.795 |
| Strict `validate` | 0.563 / 0.706 | 30.162 / 36.662 | 26.146 / 30.390 |
| `next`, 1,000 DST-aware events | 0.953 / 1.042 | 33.093 / 34.314 | — |
| Compacted `status` | 1.289 / 1.443 | 51.077 / 56.905 | — |
| Compacted `logs`, 20 results | 1.195 / 1.417 | 49.623 / 54.237 | — |
| Durable manual run, fresh store | 117.405 / 118.325 | 156.604 / 162.826 | — |
| Durable manual run, initialized store | 75.799 / 76.905 | 114.947 / 118.099 | — |
| Recover 1,000 attempts | 64.058 / 69.722 | 115.347 / 127.797 | — |

| Resource or rate | Ritual | Python | Node |
| --- | ---: | ---: | ---: |
| `next` end-to-end events/s | 1,049,000 | 30,218 | — |
| Recovery end-to-end attempts/s | 15,611 | 8,670 | — |
| Idle RSS / PSS (KiB), 17 jobs | 3,288 / 1,190 | 19,228 / 11,194 | — |
| Idle CPU slices in 2 s | 20 | 21 | — |
| Idle voluntary / involuntary switches in 2 s | 20 / 0 | 20 / 1 | — |
| Executable bytes | 1,019,824 | 14,424 | 65,848,288 |
| ELF dependency objects, total / beyond libc and loader | 2 / 0 | 4 / 2 | 43 / 41 |
| ELF closure bytes, including executable | 3,498,048 | 10,142,264 | 123,722,832 |
| Installed Python stdlib bytes, separate from ELF closure | — | 69,146,380 | — |

The journal shrank from **10,447,045 to 315,449 bytes** when compacted from 10,000 to 5,000 terminal attempts. Both readers used those same 315,449 bytes and the same marker.

| Concurrent dispatch (ms) | Ritual, deadline-aware | Ritual v0.2.0 tag, fixed tick | Python |
| --- | ---: | ---: | ---: |
| Start delay, median / p95 | 140 / 260 | 184 / 307 | 149.5 / 260 |
| Start delay, population SD / max | 89.595 / 371 | 86.487 / 360 | 94.379 / 438 |
| Within-burst spread, median / p95 | 202 / 324 | 226 / 275 | 203 / 389 |
| Peak recorded overlap in each run | 4 / 4 / 4 | 4 / 4 / 4 | 4 / 4 / 4 |

Deadline-aware waking reduced the median by 44 ms and the p95 by 47 ms. The worst sample and within-burst p95 were higher than at the tag. The daemon still serializes durable start records on one writer. A 100 ms tick is neither a bound on dispatch latency nor a guarantee about tail jitter.

### Why manual dispatch takes about 117 ms

The v0.1.0 tag reproduced the historical result: **117.122 / 119.016 ms** fresh and **76.381 / 78.651 ms** initialized, median / p95 on the same host. The old Python poller skipped the durable lifecycle; the new Python reference publishes the same three records as Ritual.

| Traced sync group (calls / median summed time in ms) | Ritual fresh | Ritual initialized | Python initialized | v0.1.0 fresh |
| --- | ---: | ---: | ---: | ---: |
| Store parent directory | 1 / 8.582 | 0 / 0 | 0 / 0 | 1 / 7.695 |
| Initial journal temp | 1 / 7.746 | 0 / 0 | 0 / 0 | 1 / 8.572 |
| Journal append | 3 / 23.913 | 3 / 24.816 | 3 / 24.822 | 3 / 24.963 |
| Marker temp | 4 / 32.582 | 3 / 23.977 | 3 / 24.096 | 4 / 32.886 |
| Store directory | 5 / 40.871 | 3 / 24.748 | 3 / 24.722 | 5 / 40.498 |
| All syncs | 14 / 113.618 | 9 / 73.633 | 9 / 73.600 | 14 / 114.639 |

These are separate five-run `strace` samples; the median of the totals need not equal the sum of the group medians. The Python fresh-store trace also had 14 syncs, taking **113.498 ms** in aggregate. None of the traced `/bin/true` runs called `nanosleep` or `clock_nanosleep`. Fresh-store creation adds five syncs; the remaining nine are the three lifecycle publications. Each journal sync protects the replayable committed prefix, the marker file sync protects the final-frame copy, and the directory sync makes the marker replacement durable. The profile shows no redundant sleep or sync to remove under this protocol.

## Historical v0.1.0 reproduction

The original benchmark at the `v0.1.0` tag used a **synthetic Python interval poller**, with a small JSON validator and a separate JSON-lines recovery fixture. It had no durable claim or equivalent crash guarantees. The old columns are retained to explain earlier published numbers.

- New process per `--version`, `validate` and manual `/bin/true` dispatch, 21 samples each. Filesystem caches remain warm. Manual time includes CLI startup, validation and exit; Ritual also creates a fresh private store and commits the lifecycle.
- Idle daemon at 100 ms ticks, 500 ms warm-up, 2 s observation. Repeat for Ritual supervising `/bin/sleep 5`, with `Running` confirmed at both ends of the sample. RSS/PSS from `smaps_rollup`, context-switch deltas from `status`, CPU time slices from `schedstat` as a wakeup proxy. The host does not expose an exact per-process wakeup counter.
- Twenty `/bin/true` starts at 251 ms intervals, 10 ms ticks. Jitter is the wall-clock millisecond just after spawn minus intended UTC milliseconds. Ritual's measurement includes the durable claim.
- Eleven process launches, each with 999 completed attempts and one interrupted `Running` (2,999 events). Fixture creation is outside timing. Ritual opens a writer with `daemon --for-ms 1` and a disabled job. The sample includes validation, torn-tail repair, recovery, the 1 ms daemon window and exit. Both systems record `Unknown` and sync. Throughput divides 1,000 by median elapsed seconds. Percentiles use nearest rank.

## Measurements

2026-12-29, 04:39 PST: AMD Ryzen 9 9900X 12-Core Processor, Linux `7.3.11-2-omarchy` x86_64, Python 3.14.10, Blood 0.0.26 release, **912,744 bytes**. Initial one-minute load 3.74.

| Elapsed milliseconds (median / p95) | Ritual | Synthetic Python |
| --- | ---: | ---: |
| `--version` | 0.217 / 0.442 | 15.416 / 16.174 |
| `validate` | 0.221 / 0.278 | 15.329 / 16.235 |
| Manual `/bin/true` end to end | 113.415 / 115.075 | 15.628 / 16.274 |
| Scheduled start minus intended | 31.000 / 36.000 | 5.500 / 10.000 |
| Recover 1,000 attempts | 37.468 / 38.671 | 29.692 / 31.228 |

| Resource or rate | Ritual | Synthetic Python |
| --- | ---: | ---: |
| Idle RSS / PSS (KiB) | 3,136 / 1,037 | 13,064 / 6,083 |
| CPU slices in 2 s (wakeup proxy) | 20 | 20 |
| Voluntary / involuntary switches in 2 s | 20 / 0 | 20 / 0 |
| Recovery (attempts/s) | 26,689 | 33,679 |

**Idle and supervising are different workloads.** Ritual used 20 CPU slices in two seconds idle (10/s), versus 1,902 (951/s) while supervising a quiet child. During supervision it used 3,152 KiB RSS, 1,053 KiB PSS and made 1,901 voluntary and 1 involuntary switch. The 1 ms poll sleep explains why the idle figure does not describe a long job.

**Recovery varies with sync latency.** Across three batches of 11 launches, Ritual medians were 37.468, 36.851 and 37.062 ms (individual samples **36.520–38.671 ms**). Python medians were 29.692, 29.101 and 29.617 ms (**27.606–32.170 ms**). An earlier 04:17 PST run on the 884,664-byte build, when `status` still performed recovery, measured 22.571 ms versus 28.726 ms. The ordering reversed. The entry point also changed, so these are separate observations. Syncs on the recovery path can dominate run-to-run variation; this test does not time individual flushes or establish a fixed ranking.

The 10 ms tick did not bound start latency. Ritual must publish a durable claim before spawn. The fresh-store manual run also pays for store creation and all lifecycle writes.
