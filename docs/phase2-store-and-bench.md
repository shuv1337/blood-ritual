# Phase 2: durable runs on one host

## What survives a crash

Use a private local directory with a filesystem that honors file locks, atomic rename and sync. Ritual creates the final directory with mode `0700` and its files with `0600` (subject to umask). The parent must exist. The writer holds a nonblocking exclusive lock on the open `daemon.lock` descriptor; the PID inside is diagnostic. A stale PID never authorizes a signal or prevents takeover. Concurrent queries read a committed snapshot. When idle, even a query can acquire the lock and perform recovery.

`journal` starts with `ritual-journal-v1`. Each line contains a CRC32, absolute byte offset and one JSON transition or watermark. CRC covers the offset and JSON. The writer appends at the committed end, calls `Fs.sync(.Stable)`, then publishes the last frame to `commit` with `std.sys.write_text` (`Fs.write`: synced sibling file, atomic rename, parent directory sync). Only after success may the in-memory index advance or a claimed job spawn. A failed publish stops the writer; reopen to learn the outcome.

| Interruption | Next exclusive open |
| --- | --- |
| Bytes written beyond `commit` | Ignore and truncate the uncommitted suffix, even invalid UTF-8. |
| Last committed journal line damaged or cut short | Restore it from `commit`. Earlier frame damage, invalid marker or unsupported schema fails closed. |
| `Claimed` published, before PID recorded | Append `Unknown`. The child may have started. |
| `Running` published, before terminal record | Append `Unknown`, preserving the recorded PID. A surviving child may still act. |
| Terminal record published, cursor still old | Re-evaluate the window; the occurrence index rejects a duplicate. |

`job_id@r<revision>@<intended_utc_ms>` is the unique claim key. The attempt ID is the one-based claim number. Watermarks cover processed schedule windows per job and revision. They advance after processing due slots; empty ticks avoid disk writes. Registration persists an initial cursor before dispatch. Intervals skip directly to the relevant suffix on restart. Windows above 100,000 considered slots fail explicitly.

Keep `journal` and `commit` together for offline backup. Stop writers first. Preserve the old directory before changing schema; v1 has no automatic migration, compaction or retry. Replay time and memory grow with history: the process rebuilds the index from the journal and keeps the latest attempt records in memory. The log limit bounds the response. This design is intended for small local histories.

## Storage choice

Both candidates passed a recovery check on Blood 0.0.26 (`5e39bf1d`). We chose the **framed journal** for the small binary and narrow single-writer contract.

- A disposable release probe linked `.Blood` `bsqlite` directly. `Database.open_rw`, `PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL`, a table with integer primary key and text state, 1,000 inserts in one committed transaction, then an uncommitted insert and `Process.exit(0)` before close. Reopening with `open_rw` and `write_tsv("select count(*) from attempts", false, 1)` returned 1,000 with no damage, seven extra WAL bytes, and an extra invalid 4,120-byte frame. The initial WAL was 41,232 bytes. Across 11 fresh databases with seven extra bytes, process start through count and close took **27.083 ms median** (load 4.51). Probe executable: **5,128,152 bytes**. The package provides transaction rollback, typed binds, indexes and checksummed WAL recovery. It also brings catalog admission, WAL/checkpoint and sidecar management; default main-file creation is `0644` before umask.
- The journal needs one append, a synced last-frame copy and an in-memory key set. The store tests cut eight bytes from a committed claim, overwrite a final line, append binary garbage and damage an interior record. The process test kills a writer after spawn and appends a torn tail. Only the final frame is redundant. Recovery timings below include three transitions per completed job, a torn tail and a durable `Unknown` update; the SQLite probe only counted rows. The two workloads do not establish a database speed ranking.

Revisit `bsqlite` for indexed history, compaction or multiple writers. No project FFI symbols, native glue or extra package dependencies were needed. Blood's `Fs` exposes mode-aware opens, locks, positional writes, truncate and sync; `Process`, `Signals` and `Clock` cover process control and monotonic waits.

## Runner boundary

`argv_command` plus `spawn_io` starts a child in its own process group. `Command.env = .Some(entries)` replaces inheritance even when empty. Captured pipes alternate zero-timeout reads, retaining at most 4,096 bytes each and discarding overflow while continuing to drain. Malformed UTF-8 becomes replacement characters, with the resulting text capped at a character boundary. Output is job-controlled. Ritual never logs the environment or command line as metadata.

`Clock.wall` determines due slots. `Clock.now` drives tick deadlines and timeouts. `Signals.wait` sleeps between ticks. During execution, the runner polls `try_wait`, reads both pipes and sleeps 1 ms on no progress. Timeout, shutdown or expiry sends SIGTERM to the leader, then SIGKILL if still alive after 150 ms. The owned `IoChild` is aborted on scope exit to reap on errors and clean up remaining group members. Detached descendants can escape. Blocking filesystem calls, spawn and OS scheduling can extend a deadline. A hard daemon death cannot guarantee termination of its children or exactly-once external effects.

## Reproduction

Use the pinned release build from the [quickstart](../README.md#quickstart). On Linux with Python 3:

```sh
tests/lifecycle.sh
bench/run-bench.sh
```

The lifecycle test launches disposable commands and checks SIGINT, SIGTERM, SIGKILL, lock contention, live status and restart. The benchmark uses a private `/mnt/data/tmp/blood-ritual-bench-*` directory, checks one-minute load below 4.8 before timing and uses only its own processes. Neither script accesses host schedules.

The comparator is a **synthetic Python interval poller**, with a small JSON validator and a separate JSON-lines recovery fixture. It has no durable claim or equivalent crash guarantees. Interpreter startup is included. These measurements cannot predict native cron or systemd performance.

- New process per `--version`, `validate` and manual `/bin/true` dispatch, 21 samples each. Filesystem caches remain warm. Manual time includes CLI startup, validation and exit; Ritual also creates a fresh private store and commits the lifecycle.
- Idle daemon at 100 ms ticks, 500 ms warm-up, 2 s observation. RSS/PSS from `smaps_rollup`, context-switch deltas from `status`, CPU time slices from `schedstat` as a wakeup proxy. The host does not expose an exact per-process wakeup counter.
- Twenty `/bin/true` starts at 251 ms intervals, 10 ms ticks. Jitter is the wall-clock millisecond just after spawn minus intended UTC milliseconds. Ritual's measurement includes the durable claim.
- Eleven process launches, each with 999 completed attempts and one interrupted `Running` (2,999 events). Fixture creation is outside timing. Ritual also repairs an appended `torn` suffix. Both record `Unknown` and sync. Throughput divides 1,000 by median elapsed seconds. Percentiles use nearest rank.

## Measurements

2026-12-29, 04:17 PST on `shuvdev`: AMD Ryzen 9 9900X 12-Core Processor, Linux `7.3.11-2-omarchy` x86_64, Python 3.14.10, Blood 0.0.26 release, **884,664 bytes**. Initial one-minute load 4.79. Timing paused before Ritual's scheduled dispatch window until load fell below 4.8 again.

| Elapsed milliseconds (median / p95) | Ritual | Synthetic Python |
| --- | ---: | ---: |
| `--version` | 0.228 / 0.471 | 14.294 / 15.125 |
| `validate` | 0.239 / 0.395 | 14.779 / 15.269 |
| Manual `/bin/true` end to end | 114.607 / 136.551 | 15.252 / 16.326 |
| Scheduled start minus intended | 31.500 / 35.000 | 5.000 / 9.000 |
| Recover 1,000 attempts | 22.571 / 23.618 | 28.726 / 40.430 |

| Resource or rate | Ritual | Synthetic Python |
| --- | ---: | ---: |
| Idle RSS / PSS (KiB) | 3,072 / 972 | 13,096 / 6,054 |
| CPU slices in 2 s (wakeup proxy) | 20 | 20 |
| Voluntary / involuntary switches in 2 s | 20 / 0 | 20 / 0 |
| Recovery (attempts/s) | 44,306 | 34,812 |

On this host, the fresh-store manual run took 114.607 ms despite sub-millisecond validation. The 10 ms polling interval also did not bound start latency: the writer must publish a claim before spawn. The comparison includes different persistence work and does not isolate the cost of individual flushes.
