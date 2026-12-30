"""Reproduce the Linux v0.2.0 benchmark. Invoke from run-bench.sh."""
from datetime import datetime
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import statistics
import subprocess
import sys
import sysconfig
import time
from zoneinfo import ZoneInfo

from journal import HEADER, attempt, frame, wall

HERE = Path(__file__).resolve().parent
R = [str(Path(sys.argv[1]).resolve())]
P = [sys.executable, "-EsB", str(HERE / "poll.py")]
NODE = shutil.which("node")
N = [NODE, str(HERE / "validate.mjs")] if NODE else None
BASE = [os.environ["RITUAL_BASELINE"]] if os.getenv("RITUAL_BASELINE") else None
OLD = [os.environ["RITUAL_V010"]] if os.getenv("RITUAL_V010") else None
MAX_LOAD = 4.8
CLI_SAMPLES = 21
RECOVERY_SAMPLES = 11
DAEMON_SAMPLES = 3
TRACE_SAMPLES = 5
START = 1767225600000  # 2026-01-01T00:00:00Z
MATCHES = 1000
LIMIT = 20
IDLE_TICK = 100
DISPATCH_TICK = 100
DISPATCH_INTERVAL = 1103
DISPATCH_BURSTS = 5
DISPATCH_JOBS = 4
DISPATCH_LEAD_MS = 1100
DISPATCH_DURATION_MS = 6350

if Path.cwd().parent != Path("/mnt/data/tmp") or not Path.cwd().name.startswith("blood-ritual-bench-"):
    raise SystemExit("run this benchmark via bench/run-bench.sh")

load_samples = []


def gate(record=True):
    load = os.getloadavg()[0]
    if load >= MAX_LOAD:
        print("Waiting for one-minute load < 4.8", file=sys.stderr, flush=True)
        while load >= MAX_LOAD:
            time.sleep(10)
            load = os.getloadavg()[0]
    if record:
        load_samples.append(load)
    return load


def command(argv):
    return subprocess.check_output(argv, timeout=30, text=True)


def timed(argv):
    gate()
    start = time.perf_counter_ns()
    output = command(argv)
    return (time.perf_counter_ns() - start) / 1e6, output


def summary(values):
    ordered = sorted(values)
    return dict(n=len(values), median=statistics.median(values),
                p95=ordered[(95 * len(values) - 1) // 100], min=ordered[0], max=ordered[-1],
                stddev=statistics.pstdev(values), samples=values)


def cli_samples(commands, check, count=CLI_SAMPLES, prepare=None):
    # Interleave implementations and reverse order every repetition.
    samples = {name: [] for name in commands}
    for i in range(count):
        order = list(commands) if i % 2 == 0 else list(reversed(commands))
        for name in order:
            args = commands[name]
            if prepare:
                args = prepare(args, name, i)
            ms, output = timed(args)
            check(output)
            samples[name].append(ms)
    return {name: summary(values) for name, values in samples.items()}


def spec(path, value):
    Path(path).write_text(json.dumps(value), encoding="utf-8")
    return path


def daemon(binary, path, directory, tick, duration):
    return binary + ["daemon", path, "--state-dir", str(directory), "--json",
                     "--tick-ms", str(tick), "--for-ms", str(duration)]


def read_store(binary, action, state, *flags):
    return binary + [action, "--state-dir", str(state), "--json", *flags]


def interval(name, every, anchor, argv):
    return dict(id=name, argv=argv, revision=1, catch_up="Latest",
                schedule=dict(type="Interval", every_ms=every, anchor_utc_ms=anchor))


def validation_check(job, implementations):
    valid = dict(ok=True, jobs=1, diagnostics=[], events=[])
    invalid = [
        dict(job, extra=True), dict(job, revision=True), dict(job, argv=[]),
        dict(job, timezone="Invalid/Zone"),
        dict(job, schedule=dict(type="Cron", expression="61 1-2 * JAN-DEC/1 *")),
        dict(job, schedule=dict(type="Cron", expression="30 1-2 * JAN-DEC/0 *")),
        dict(job, schedule=dict(job["schedule"], unexpected="value")),
    ]
    Path("invalid-syntax.json").write_text("{", encoding="utf-8")
    invalid_paths = [spec(f"invalid-{i}.json", case) for i, case in enumerate(invalid)]
    for binary in implementations.values():
        assert json.loads(command(binary + ["validate", "calendar.json", "--json"])) == valid
        for path in invalid_paths + ["invalid-syntax.json"]:
            result = subprocess.run(binary + ["validate", path, "--json"], capture_output=True, timeout=15)
            assert result.returncode == 1 and not json.loads(result.stdout)["ok"], (binary, path)
    return len(invalid_paths) + 1


def schedule():
    args = ["next", "calendar.json", "--from", str(START), "--count", str(MATCHES), "--json"]
    expected = json.loads(command(P + args))
    assert expected == json.loads(command(R + args))
    matches = {e["id"]["intended_instant_utc_ms"] for e in expected["events"]}
    assert len(matches) == MATCHES

    def instant(text):
        return int(datetime.fromisoformat(text).timestamp() * 1000)

    # Independent checks that the sample actually includes a gap and a fold.
    assert instant("2026-03-08T09:30:00Z") in matches
    assert instant("2026-03-08T10:30:00Z") not in matches
    assert all(instant(f"2026-11-01T{hour}:30:00Z") in matches for hour in ("08", "09", "10"))

    def check(output):
        assert json.loads(output) == expected

    result = cli_samples({"ritual": R + args, "python": P + args}, check)
    for entry in result.values():
        entry["matches_per_second"] = 1000 * MATCHES / entry["median"]
    return result


def counters(pid):
    proc = Path("/proc") / str(pid)
    wanted = ("Rss", "Pss", "voluntary_ctxt_switches", "nonvoluntary_ctxt_switches")
    fields = {}
    for name in ("status", "smaps_rollup"):
        for line in (proc / name).read_text().splitlines():
            key, _, value = line.partition(":")
            if key in wanted:
                fields[key] = int(value.split()[0])
    fields["slices"] = int((proc / "schedstat").read_text().split()[2])
    return fields


def await_state(child, predicate, timeout=4):
    end = time.monotonic() + timeout
    while not (result := predicate()):
        assert child.poll() is None and time.monotonic() < end, "writer never reached expected state"
        time.sleep(.005)
    return result


def idle_jobs():
    cron_jobs = [
        ("invoice-export", "America/Los_Angeles", "MON-FRI"),
        ("rotate-reports", "America/New_York", "*"),
        ("mirror-index", "Europe/London", "MON-FRI"),
        ("inventory-check", "Asia/Tokyo", "*"),
        ("archive-cleanup", "Europe/Berlin", "SUN"),
        ("prepare-digest", "Australia/Sydney", "MON-SAT"),
        ("health-report", "Asia/Kolkata", "*"),
        ("calendar-export", "America/Chicago", "MON-FRI"),
        ("verify-archive", "Pacific/Auckland", "SAT"),
    ]
    jobs = []
    for index, (name, zone, days) in enumerate(cron_jobs):
        hour = (datetime.now(ZoneInfo(zone)).hour + 2 + index % 6) % 24
        jobs.append(dict(id=name, revision=1, argv=["/bin/true"], timezone=zone,
                         schedule=dict(type="Cron", expression=f"{index * 5} {hour} * * {days}")))
    for name, ms in [("refresh-status", 30000), ("rollup", 60000), ("snapshot", 600000),
                     ("prune-cache", 1800000), ("sync-index", 3600000), ("scan-inventory", 7200000)]:
        jobs.append(interval(name, ms, wall() + ms, ["/bin/true"]))
    for name, hours in [("rotate-token", 8), ("monthly-export", 48)]:
        jobs.append(dict(id=name, revision=1, argv=["/bin/true"],
                         schedule=dict(type="OneShot", at_utc_ms=wall() + hours * 3600000)))
    assert len(jobs) == 17
    return jobs


def idle():
    samples = {"ritual": [], "python": []}
    path = spec("idle.json", dict(jobs=idle_jobs()))
    for i in range(DAEMON_SAMPLES):
        for name, binary in (("ritual", R), ("python", P)):
            state = Path(f"idle-{name}-{i}")
            marker = state / "commit"
            gate()
            with subprocess.Popen(daemon(binary, path, state, IDLE_TICK, 4000),
                                  stdout=subprocess.PIPE) as child:
                try:
                    await_state(child, lambda: marker.exists() and b"monthly-export@r1" in marker.read_bytes())
                    time.sleep(.5)
                    before = counters(child.pid)
                    time.sleep(2)
                    after = counters(child.pid)
                    report, _ = child.communicate(timeout=6)
                    assert child.returncode == 0
                finally:
                    if child.poll() is None:
                        child.kill()
            status = json.loads(report)
            assert len(status["watermarks"]) == 17 and not any(status["counts"].values())
            samples[name].append(dict(rss_kib=before["Rss"], pss_kib=before["Pss"],
                                      slices_2s=after["slices"] - before["slices"],
                                      voluntary_2s=after["voluntary_ctxt_switches"] - before["voluntary_ctxt_switches"],
                                      involuntary_2s=after["nonvoluntary_ctxt_switches"] - before["nonvoluntary_ctxt_switches"]))
    return {name: {metric: summary([s[metric] for s in records]) for metric in records[0]}
            for name, records in samples.items()}


def fixture(directory, attempts, interrupted=False):
    directory = Path(directory)
    directory.mkdir(mode=0o700)
    data = bytearray(HEADER)
    records = [{"Watermark": dict(key="history@r1", through=attempts)}]
    for i in range(1, attempts + 1):
        claimed = attempt(i, "history", 1, i)
        variants = [claimed]
        if not interrupted or i != attempts - 1:
            running = dict(claimed, state="Running", pid=123, started_utc_ms=i + 1)
            variants.append(running)
            if not interrupted or i < attempts - 1:
                variants.append(dict(running, state="Succeeded", finished_utc_ms=i + 2,
                                     exit_code=0, stdout_preview="synthetic output\n"))
        records.extend({"Transition": {"0": record}} for record in variants)
    tip = HEADER
    for record in records:
        tip = frame(len(data), record)
        data.extend(tip)
    stored = data[:-8] + b"\xffpartial-tail" if interrupted else data
    (directory / "journal").write_bytes(stored)
    (directory / "commit").write_bytes(tip)
    return len(data), tip


def compacted_reads():
    before, _ = fixture("compacted", 10000)
    status = json.loads(command(daemon(R, "disabled.json", "compacted", 100, 1)))
    assert status["counts"]["Succeeded"] == 5000 and status["watermarks"] == {"history@r1": 10000}
    after = Path("compacted/journal.next").stat().st_size
    result = dict(before_attempts=10000, after_attempts=5000, journal_bytes_before=before,
                  journal_bytes_after=after)
    for action in ("status", "logs"):
        flags = ("--job", "history", "--limit", str(LIMIT)) if action == "logs" else ()
        commands = {name: read_store(binary, action, "compacted", *flags)
                    for name, binary in (("ritual", R), ("python", P))}
        expected = json.loads(command(commands["ritual"]))
        if action == "logs":
            assert [r["attempt_id"] for r in expected] == list(range(10000, 10000 - LIMIT, -1))
            assert all(r["stdout_preview"] == "synthetic output\n" for r in expected)

        def check(output):
            assert json.loads(output) == expected

        result[action] = cli_samples(commands, check)
    return result


def manual_checks(output):
    row = json.loads(output)
    assert row["state"] == "Succeeded" and row["exit_code"] == 0
    assert row["pid"] > 1 and row["started_utc_ms"] <= row["finished_utc_ms"]
    assert row["stdout_preview"] == row["stderr_preview"] == ""


def run_args(binary, state):
    return binary + ["run", "manual.json", "--job", "manual", "--state-dir", str(state), "--json"]


def manual(mode):
    implementations = {"ritual": R, "python": P}
    if OLD:
        implementations["ritual_v010"] = OLD

    def prepare(binary, name, i):
        state = f"manual-{mode}-{name}-{i}"
        if mode == "initialized":
            command(daemon(binary, "disabled.json", state, 100, 1))
        return run_args(binary, state)

    return cli_samples(implementations, manual_checks, prepare=prepare)


def profile():
    strace = shutil.which("strace")
    if not strace:
        return None
    implementations = {"ritual": R, "python": P}
    if OLD:
        implementations["ritual_v010"] = OLD
    table = {}
    for name, binary in implementations.items():
        table[name] = {}
        for mode in ("fresh", "initialized"):
            totals = {}
            for i in range(TRACE_SAMPLES):
                state = f"trace-{name}-{mode}-{i}"
                if mode == "initialized":
                    command(daemon(binary, "disabled.json", state, 100, 1))
                trace = f"{state}.txt"
                gate()
                before = time.perf_counter_ns()
                output = command([strace, "-qq", "-yy", "-T", "-o", trace,
                                  "-e", "trace=fsync,fdatasync,nanosleep,clock_nanosleep",
                                  *run_args(binary, state)])
                elapsed = (time.perf_counter_ns() - before) / 1e6
                manual_checks(output)
                writes = dict(parent_directory=[], journal=[], commit_temp=[], journal_temp=[],
                              state_directory=[], sleep=[])
                for line in Path(trace).read_text().splitlines():
                    duration = re.search(r"<([0-9.]+)>$", line)
                    if not duration:
                        continue
                    if "nanosleep(" in line:
                        key = "sleep"
                    elif "/.commit.blood-tmp-" in line:
                        key = "commit_temp"
                    elif "/.journal.blood-tmp-" in line:
                        key = "journal_temp"
                    elif f"/{state}/journal>" in line:
                        key = "journal"
                    elif f"/{state}>" in line:
                        key = "state_directory"
                    elif "/blood-ritual-bench-" in line:
                        key = "parent_directory"
                    else:
                        raise AssertionError(f"unclassified trace line: {line}")
                    writes[key].append(1000 * float(duration[1]))
                expected = (1, 3, 4, 1, 5) if mode == "fresh" else (0, 3, 3, 0, 3)
                assert tuple(len(writes[key]) for key in list(writes)[:5]) == expected, writes
                for key, durations in writes.items():
                    entry = totals.setdefault(key, dict(calls=[], total_ms=[]))
                    entry["calls"].append(len(durations))
                    entry["total_ms"].append(sum(durations))
                totals.setdefault("all_syncs", dict(calls=[], total_ms=[]))
                totals["all_syncs"]["calls"].append(sum(expected))
                totals["all_syncs"]["total_ms"].append(sum(sum(v) for k, v in writes.items() if k != "sleep"))
                totals.setdefault("traced_process_ms", []).append(elapsed)
            table[name][mode] = totals
    return table


def recovery():
    samples = {"ritual": [], "python": []}
    for i in range(RECOVERY_SAMPLES):
        order = [("ritual", R), ("python", P)][::(-1 if i % 2 else 1)]
        for name, binary in order:
            state = Path(f"recovery-{name}-{i}")
            size, tip = fixture(state, 1000, interrupted=True)
            ms, output = timed(daemon(binary, "disabled.json", state, 100, 1))
            counts = json.loads(output)["counts"]
            assert counts["Succeeded"] == 998 and counts["Unknown"] == 2 and sum(counts.values()) == 1000
            assert (state / "journal").read_bytes()[size - len(tip):size] == tip
            claimed, running = reversed(json.loads(command(read_store(binary, "logs", state, "--limit", "2"))))
            assert claimed["state"] == running["state"] == "Unknown"
            assert claimed["pid"] is None and running["pid"] == 123
            samples[name].append(ms)
    return {name: dict(summary(values), attempts_per_second=1e6 / statistics.median(values))
            for name, values in samples.items()}


def crash_check():
    """Kill both writers mid-job, verify identity and side effects across restart."""
    for name, binary in (("ritual", R), ("python", P)):
        state = Path(f"crash-{name}")
        calls = Path(f"calls-{name}")
        path = spec(f"crash-{name}.json",
                    dict(id="crash", revision=1, catch_up="Latest", schedule=dict(type="OneShot", at_utc_ms=0),
                         argv=["/bin/sh", "-c", f"echo ran >> {calls}; exec /bin/sleep 2"]))
        with subprocess.Popen(daemon(binary, path, state, 100, 3000), stdout=subprocess.PIPE) as child:
            try:
                def running_row():
                    if not calls.exists():
                        return None
                    rows = json.loads(command(read_store(binary, "logs", state)))
                    return next((row for row in rows if row["state"] == "Running"), None)

                running = await_state(child, running_row)
                child.send_signal(signal.SIGKILL)
                child.communicate(timeout=5)
                assert child.returncode == -signal.SIGKILL
            finally:
                if child.poll() is None:
                    child.kill()
        with (state / "journal").open("ab") as target:
            target.write(b"\xffuncommitted")
        report = json.loads(command(daemon(binary, path, state, 100, 150)))
        row, = json.loads(command(read_store(binary, "logs", state)))
        assert report["counts"]["Unknown"] == 1 and row["occurrence_id"] == running["occurrence_id"]
        assert row["state"] == "Unknown" and row["pid"] == running["pid"]
        assert calls.read_text() == "ran\n" and b"\xffuncommitted" not in (state / "journal").read_bytes()
    return ["ritual", "python"]


def dispatch():
    implementations = {"ritual": R, "python": P}
    if BASE:
        implementations["ritual_fixed_tick"] = BASE
    samples = {name: [] for name in implementations}
    for i in range(DAEMON_SAMPLES):
        order = list(implementations) if i % 2 == 0 else list(reversed(implementations))
        for name in order:
            gate()
            binary = implementations[name]
            anchor = wall() + DISPATCH_LEAD_MS
            jobs = [interval(f"burst-{j}", DISPATCH_INTERVAL, anchor, ["/bin/sleep", "0.30"])
                    for j in range(DISPATCH_JOBS)]
            path = spec("dispatch.json", dict(jobs=jobs, max_concurrent=DISPATCH_JOBS))
            state = f"dispatch-{name}-{i}"
            command(daemon(binary, path, state, DISPATCH_TICK, DISPATCH_DURATION_MS))
            rows = json.loads(command(read_store(binary, "logs", state, "--limit", "100")))
            expected = {(j["id"], anchor + n * DISPATCH_INTERVAL)
                        for j in jobs for n in range(DISPATCH_BURSTS)}
            observed = {(r["job_id"], r["intended_utc_ms"]) for r in rows}
            assert len(rows) == len(expected) and observed == expected, (name, i, expected - observed, observed - expected)
            invalid = [r for r in rows if r["state"] != "Succeeded"
                       or r["started_utc_ms"] < r["intended_utc_ms"]]
            assert not invalid, (name, i, invalid)
            burst_latencies = {}
            peak = 0
            for row in rows:
                due, started = row["intended_utc_ms"], row["started_utc_ms"]
                burst_latencies.setdefault(due, []).append(started - due)
                peak = max(peak, sum(r["started_utc_ms"] <= started < r["finished_utc_ms"] for r in rows))
            assert peak > 1, "dispatch workload did not overlap"
            samples[name].append((list(burst_latencies.values()), peak))
    return {name: dict(start_latency_ms=summary([ms for bursts, _ in runs for burst in bursts for ms in burst]),
                       burst_spread_ms=summary([max(b) - min(b) for bursts, _ in runs for b in bursts]),
                       peak_active=[peak for _, peak in runs])
            for name, runs in samples.items()}


def footprint(binary):
    executable = Path(binary).resolve()
    paths = set()
    for line in command(["ldd", str(executable)]).splitlines():
        match = re.search(r"(?:=>\s+|^\s*)(/\S+)", line)
        if match:
            paths.add(Path(match[1]).resolve())
    base_os_objects = [p for p in paths if re.match(r"(libc\.so|ld-linux)", p.name)]
    return dict(executable_bytes=executable.stat().st_size, elf_objects=len(paths),
                elf_objects_bytes=sum(p.stat().st_size for p in paths),
                non_base_os_elf_objects=len(paths) - len(base_os_objects),
                elf_closure_bytes=executable.stat().st_size + sum(p.stat().st_size for p in paths))


def metadata():
    cpu = next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
               if line.startswith("model name"))
    tzdata = Path("/usr/share/zoneinfo/tzdata.zi").read_text().splitlines()[0].removeprefix("# version ")
    binaries = {name: command(["sha256sum", value[0]]).split()[0]
                for name, value in (("ritual", R), ("ritual_fixed_tick", BASE), ("ritual_v010", OLD)) if value}
    version = command(R + ["--version"]).strip()
    assert version.startswith("ritual 0.2.")
    assert not BASE or command(BASE + ["--version"]).strip() == "ritual 0.2.0"
    assert not OLD or command(OLD + ["--version"]).strip() == "ritual 0.1.0"
    device = command(["findmnt", "-n", "-o", "SOURCE", "-T", "."]).strip().split("[", 1)[0]
    transports = []
    if device.startswith("/dev/") and shutil.which("lsblk"):
        transports = sorted(set(command(["lsblk", "-sno", "TRAN", device]).split()))
    return dict(started_pacific=datetime.now(ZoneInfo("America/Los_Angeles")).isoformat(timespec="seconds"),
                cpu=cpu, kernel=platform.release(), architecture=platform.machine(),
                filesystem=command(["findmnt", "-n", "-o", "FSTYPE", "-T", "."]).strip(),
                storage_transports=transports,
                tzdata=tzdata, blood=sys.argv[2], ritual=version, binary_sha256=binaries,
                python=platform.python_version(), node=command([NODE, "--version"]).strip() if NODE else None,
                cache="warm filesystem; new process per CLI sample",
                fixed_tick_base="948970d6bdb35721ca8c5e7356d98655932afca5" if BASE else None,
                v010_base="53d3f4e855cb176abb171a8a0e6a92333a1a4940" if OLD else None)


def main():
    preflight_load = gate(record=False)
    host = metadata()
    job = dict(id="calendar", argv=["/bin/true"], revision=1, timezone="America/Los_Angeles",
               schedule=dict(type="Cron", expression="30 1-2 * JAN-DEC/1 *"), dst_gap="Skip", dst_fold="Both")
    spec("calendar.json", job)
    manual_job = interval("manual", 60000, 8000000000000, ["/bin/true"])
    spec("manual.json", manual_job)
    spec("disabled.json", dict(manual_job, enabled=False))
    validators = {"ritual": R, "python": P}
    if N:
        validators["node"] = N
    invalid_cases = validation_check(job, validators)

    def check_version(output):
        assert output.strip()

    def check_validate(output):
        assert json.loads(output) == dict(ok=True, jobs=1, diagnostics=[], events=[])

    results = dict(schema=1, host=host)
    results["workload"] = dict(validation_job=job, invalid_validation_cases=invalid_cases,
                               next_from_utc_ms=START, next_count=MATCHES,
                               idle_jobs=17, idle_tick_ms=IDLE_TICK,
                               dispatch_jobs=DISPATCH_JOBS, dispatch_bursts_per_run=DISPATCH_BURSTS,
                               dispatch_interval_ms=DISPATCH_INTERVAL, dispatch_tick_ms=DISPATCH_TICK,
                               dispatch_lead_ms=DISPATCH_LEAD_MS, dispatch_duration_ms=DISPATCH_DURATION_MS,
                               recovery_attempts=1000, load_threshold=MAX_LOAD)
    results["cli_ms"] = {
        "version": cli_samples({name: cmd + ["--version"] for name, cmd in validators.items()}, check_version),
        "validate": cli_samples({name: cmd + ["validate", "calendar.json", "--json"]
                                 for name, cmd in validators.items()}, check_validate),
        "next": schedule(),
    }
    print("CLI and DST checks passed", file=sys.stderr, flush=True)
    results["idle"] = idle()
    print("Idle memory sampled", file=sys.stderr, flush=True)
    results["compacted"] = compacted_reads()
    results["manual_ms"] = {mode: manual(mode) for mode in ("fresh", "initialized")}
    results["profile"] = profile()
    results["crash_check"] = crash_check()
    results["recovery_ms"] = recovery()
    print("Store reads, durability trace and crash recovery checked", file=sys.stderr, flush=True)
    results["dispatch"] = dispatch()
    sizes = {"ritual": footprint(R[0]), "python": footprint(P[0])}
    py_stdlib = Path(sysconfig.get_path("stdlib"))
    sizes["python"]["installed_stdlib_bytes"] = sum(
        f.stat().st_size for f in py_stdlib.rglob("*") if f.is_file()
        and not f.is_symlink() and not {"site-packages", "dist-packages"}.intersection(f.relative_to(py_stdlib).parts))
    if NODE:
        sizes["node"] = footprint(NODE)
    results["footprint"] = sizes
    host.update(preflight_load=preflight_load, highest_window_load=max(load_samples),
                timing_windows=len(load_samples))
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
