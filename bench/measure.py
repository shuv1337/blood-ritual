"""Linux measurements. Run via run-bench.sh in a fresh, private directory."""
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import time
import zlib

R = [sys.argv[1]]
P = [sys.executable, "-IB", str(Path(__file__).with_name("poll.py"))]
assert str(Path.cwd()).startswith("/mnt/data/tmp/blood-ritual-bench-")


def gate():
    # A competing build can begin between windows. Wait outside the sample.
    if os.getloadavg()[0] >= 4.8:
        print("Timing paused until one-minute load < 4.8", flush=True)
        while os.getloadavg()[0] >= 4.8:
            time.sleep(10)


def command(argv):
    return subprocess.check_output(argv, timeout=20, text=True)


def describe(label, values):
    median = statistics.median(values)
    p95 = sorted(values)[(95 * len(values) - 1) // 100]
    print(f"{label}: n={len(values)} median={median:.3f} p95={p95:.3f} ms", flush=True)
    return median


def spec(name, anchor):
    job = dict(id="probe", argv=["/bin/true"], revision=1, catch_up="Latest",
               schedule=dict(type="Interval", anchor_utc_ms=anchor, every_ms=251))
    Path(name).write_text(json.dumps(job))
    return name


def daemon(binary, path, directory, tick, duration):
    if binary == P:
        return P + ["daemon", path, str(tick), str(duration)]
    return R + ["daemon", path, "--state-dir", directory, "--json",
                "--tick-ms", str(tick), "--for-ms", str(duration)]


def counters(pid):
    proc = Path("/proc") / str(pid)
    fields = {}
    for name in ["status", "smaps_rollup"]:
        for line in (proc / name).read_text().splitlines():
            key, _, value = line.partition(":")
            if key in ("Rss", "Pss", "voluntary_ctxt_switches", "nonvoluntary_ctxt_switches"):
                fields[key] = int(value.split()[0])
    fields["slices"] = int((proc / "schedstat").read_text().split()[2])
    return fields


def resources(binary, path, state="idle"):
    gate()
    with subprocess.Popen(daemon(binary, path, state, 100, 3000),
                          stdout=subprocess.PIPE) as child:
        time.sleep(.5)
        if state == "supervising":
            assert b'"Running"' in (Path(state) / "commit").read_bytes()
        before = counters(child.pid)
        time.sleep(2)
        after = counters(child.pid)
        if state == "supervising":
            assert b'"Running"' in (Path(state) / "commit").read_bytes()
        child.communicate(timeout=5)
        assert child.returncode == 0
    print(state, "KiB", before["Rss"], before["Pss"], "2s delta",
          {k: after[k] - before[k] for k in ("slices", "voluntary_ctxt_switches",
                                             "nonvoluntary_ctxt_switches")}, flush=True)


def jitter(binary):
    gate()
    anchor = time.time_ns() // 1_000_000 + 500
    path = spec("jitter.json", anchor)
    result = command(daemon(binary, path, "scheduled", 10, 5400))
    if binary == P:
        samples = json.loads(result)
    else:
        rows = json.loads(command(R + ["logs", "--state-dir", "scheduled", "--json", "--limit", "100"]))
        assert all(row["state"] == "Succeeded" for row in rows)
        samples = [row["started_utc_ms"] - row["intended_utc_ms"] for row in rows]
    assert len(samples) == 20, samples
    describe("scheduled start minus intended", samples)


def seed():
    # One full 3-transition history per attempt, except the last interrupted
    # after Running. Use the release binary's serialized fields as the template.
    row = json.loads(command(R + ["run", "idle.json", "--job", "probe",
                                  "--state-dir", "template", "--json"]))
    journal = bytearray(b"ritual-journal-v1\n")
    baseline = bytearray()
    for i in range(1, 1001):
        for state in ("Claimed", "Running", "Succeeded"):
            if i == 1000 and state == "Succeeded":
                break
            item = dict(row, attempt_id=i, occurrence_id=f"probe@r1@{i}",
                        intended_utc_ms=i, state=state)
            if state != "Succeeded":
                item.update(exit_code=None, finished_utc_ms=None)
            if state == "Claimed":
                item.update(pid=None, started_utc_ms=None)
            payload = json.dumps(item, separators=(",", ":")).encode()
            baseline.extend(payload + b"\n")
            body = str(len(journal)).encode() + b'\t{"Transition":{"0":' + payload + b'}}'
            tip = str(zlib.crc32(body)).encode() + b"\t" + body + b"\n"
            journal.extend(tip)
    return journal, tip, baseline


def recovery(binary, fixture):
    journal, tip, baseline = fixture
    # Open as a writer without registering any schedules or spawning a child.
    disabled = dict(json.loads(Path("idle.json").read_text()), enabled=False)
    Path("disabled.json").write_text(json.dumps(disabled))
    samples = []
    for i in range(11):
        if binary == P:
            Path("poll.log").write_bytes(baseline)
            argv = P + ["recover"]
        else:
            directory = Path(f"restore-{i}")
            directory.mkdir(mode=0o700)
            (directory / "journal").write_bytes(journal + b"torn")
            (directory / "commit").write_bytes(tip)
            argv = daemon(R, "disabled.json", str(directory), 100, 1)
        gate()
        start = time.perf_counter_ns()
        result = command(argv)
        samples.append((time.perf_counter_ns() - start) / 1e6)
        if binary == R:
            counts = json.loads(result)["counts"]
            assert counts["Succeeded"] == 999 and counts["Unknown"] == 1
            assert not (directory / "journal").read_bytes().startswith(b"torn", len(journal))
        else:
            assert int(result) == 1
    ms = describe("recovery", samples)
    print(f"range={min(samples):.3f}..{max(samples):.3f} ms", flush=True)
    print(f"{1e6 / ms:.0f} attempts/s", flush=True)


def main():
    print(platform.release(), platform.machine(), platform.python_version(),
          os.getloadavg(), Path(R[0]).stat().st_size, "bytes", flush=True)
    path = spec("idle.json", 8000000000000)
    fixture = seed()
    for name, binary in [("Ritual", R), ("synthetic Python", P)]:
        print(name, flush=True)
        for args in [["--version"], ["validate", path], ["run", path]]:
            samples = []
            for i in range(21):
                argv = binary + args
                if args[0] == "run" and binary == R:
                    argv += ["--job", "probe", "--state-dir", f"manual-{i}"]
                gate()
                start = time.perf_counter_ns()
                command(argv)
                samples.append((time.perf_counter_ns() - start) / 1e6)
            describe(args[0], samples)
        resources(binary, path)
        if binary == R:
            sleeper = dict(id="quiet", revision=1, catch_up="Latest", argv=["/bin/sleep", "5"],
                           schedule=dict(type="OneShot", at_utc_ms=0))
            Path("quiet.json").write_text(json.dumps(sleeper))
            resources(binary, "quiet.json", "supervising")
        jitter(binary)
        recovery(binary, fixture)


if __name__ == "__main__":
    main()
