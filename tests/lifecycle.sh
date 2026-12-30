#!/usr/bin/env bash
# Process-level companion to the Blood tests. Signal only our own Popen child.
set -euo pipefail
umask 077
binary=$(realpath "${RITUAL_BIN:-/mnt/data/build/blood-ritual/ritual}")
test -x "$binary"
dir=$(mktemp -d /mnt/data/tmp/blood-ritual-test-XXXXXXXX)
cleanup() {
    [[ "$(realpath -m "${dir:?}")" == /mnt/data/tmp/blood-ritual-test-* ]] &&
        rm -rf -- "${dir:?}"
}
trap cleanup EXIT
cd "${dir:?}"
export TMPDIR="$dir" RITUAL_TEST_SECRET=hidden
python3 -IB - "$binary" <<'PY'
import json
import os
from pathlib import Path
import signal
from statistics import median
import subprocess
import sys
import time
import zlib

binary = sys.argv[1]
assert subprocess.check_output([binary, "--version"]) == b"ritual 0.2.1\n"

def write(spec):
    Path("new.json").write_text(json.dumps(spec))
    Path("new.json").replace("spec.json")

def once(name, argv, **kwargs):
    return dict(id=name, revision=1, catch_up="Latest", schedule=dict(type="OneShot", at_utc_ms=0),
                argv=argv, **kwargs)

def query(state, command="logs"):
    return json.loads(subprocess.check_output([binary, command, "--state-dir", str(state), "--json"], timeout=3))

def wait(proc, predicate):
    end = time.monotonic() + 6
    while not predicate():
        assert proc.poll() is None and time.monotonic() < end
        time.sleep(.01)

def daemon(state, *extra, tick=20):
    return [binary, "daemon", "spec.json", "--tick-ms", str(tick), "--state-dir", str(state), "--json", *extra]

for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
    state = Path(sig.name)
    job = dict(id="once", revision=1, catch_up="Latest", cwd=os.getcwd(),
               schedule=dict(type="OneShot", at_utc_ms=0),
               argv=["/bin/sh", "-c", f'test -z "$RITUAL_TEST_SECRET" && echo ran >> {sig.name}.calls; exec /bin/sleep 2'])
    write(dict(jobs=[job, dict(job, id="sibling")]))
    flags = ["--state-dir", str(state), "--json"]
    command = daemon(state)
    calls = Path(f"{sig.name}.calls")
    with subprocess.Popen(command, stdout=subprocess.PIPE) as proc:
        try:
            wait(proc, lambda: calls.exists() and calls.read_text() == "ran\n" * 2
                 and query(state, "status")["counts"]["Running"] == 2)
            live = json.loads(subprocess.check_output([binary, "status", *flags]))
            assert live["writer_pid"] == proc.pid and live["counts"]["Running"] == 2
            duplicate = subprocess.run(command, timeout=1, capture_output=True)
            assert duplicate.returncode == 1 and not json.loads(duplicate.stdout)["ok"]
            proc.send_signal(sig)
            proc.communicate(timeout=2)
            assert proc.returncode == (-sig if sig == signal.SIGKILL else 0)
        finally:
            if proc.poll() is None:
                proc.kill()
    with (state / "journal").open("ab") as f:
        f.write(b"\xffpartial")
    if sig == signal.SIGKILL:
        snapshot = {p: p.read_bytes() for p in state.iterdir()}
        idle = json.loads(subprocess.check_output([binary, "status", *flags]))
        assert not idle["writer_active"] and idle["counts"]["Running"] == 2
        assert json.loads(subprocess.check_output([binary, "logs", *flags]))[0]["state"] == "Running"
        assert snapshot == {p: p.read_bytes() for p in state.iterdir()}
    report = json.loads(subprocess.check_output(command + ["--for-ms", "100"], timeout=3))
    expected = "Unknown" if sig == signal.SIGKILL else "Cancelled"
    assert report["counts"][expected] == 2
    rows = json.loads(subprocess.check_output([binary, "logs", *flags]))
    assert len(rows) == 2 and all(r["state"] == expected for r in rows) and calls.read_text() == "ran\n" * 2
    print(sig.name, "2", expected, "no replay")

slow = once("slow", ["/bin/sleep", "1.5"])
fast = dict(once("fast", ["/bin/true"]), schedule=dict(type="Interval", every_ms=200))
stubborn = once("timeout", ["/bin/sh", "-c", "trap '' TERM; exec /bin/sleep 10"],
                timeout_ms=150, kill_grace_ms=100)
write(dict(jobs=[slow, fast, stubborn]))
subprocess.check_output(daemon("concurrent", "--for-ms", "2100"), timeout=5)
rows = query("concurrent")
long = next(r for r in rows if r["job_id"] == "slow")
timed = next(r for r in rows if r["job_id"] == "timeout")
assert long["state"] == "Succeeded" and timed["state"] == "TimedOut" and timed["signal"] == signal.SIGKILL
assert 240 <= timed["finished_utc_ms"] - timed["started_utc_ms"] < 1000
early = [r for r in rows if r["job_id"] == "fast" and r["state"] == "Succeeded"
         and r["finished_utc_ms"] < long["finished_utc_ms"]]
assert len(early) >= 4, rows
print("concurrent:", len(early), "fast completions during 1.5 s sibling; independent TERM/KILL")

# Seed a committed V1 window. Five simultaneous eligible slots, then no
# further arrivals for a minute. This makes queue depth observable exactly.
def seed(path, records):
    directory = Path(path)
    directory.mkdir(mode=0o700)
    data = bytearray(b"ritual-journal-v1\n")
    for record in records:
        payload = json.dumps(record, separators=(",", ":")).encode()
        body = str(len(data)).encode() + b"\t" + payload
        tip = str(zlib.crc32(body)).encode() + b"\t" + body + b"\n"
        data.extend(tip)
    (directory / "journal").write_bytes(data)
    (directory / "commit").write_bytes(tip)
    return len(data)

for policy, expected, peak in [("Skip", 1, 1), ({"Queue": {"max_depth": 2}}, 3, 1), ("Allow", 5, 2)]:
    state = f"batch-{expected}"
    anchor = int(time.time() * 1000) - 240100
    seed(state, [{"Watermark": dict(key="batch@r1", through=anchor-1)}])
    batch = dict(id="batch", revision=1, argv=["/bin/sleep", ".16"], overlap=policy,
                 schedule=dict(type="Interval", every_ms=60000, anchor_utc_ms=anchor), catch_up={"Bounded": {"max_runs": 5}})
    write(dict(max_concurrent=1, jobs=[batch]))
    subprocess.check_output(daemon(state, "--max-concurrent", "2", "--for-ms", "1500"), timeout=4)
    rows = query(state)[::-1]
    assert [r["intended_utc_ms"] for r in rows] == [anchor + i*60000 for i in range(expected)], rows
    assert all(r["state"] == "Succeeded" for r in rows)
    assert max(sum(r["started_utc_ms"] <= x["started_utc_ms"] < r["finished_utc_ms"] for r in rows)
               for x in rows) == peak
    print(policy, "completed", expected, "peak", peak)

write(dict(max_concurrent=1, jobs=[once("occupy", ["/bin/sleep", ".3"]), once("later", ["/bin/true"]),
                                 dict(once("expired", ["/bin/true"]), catch_up="Skip", misfire_grace_ms=1)]))
subprocess.check_output(daemon("slots", "--for-ms", "1100"), timeout=4)
rows = query("slots")
assert [r["job_id"] for r in rows] == ["later", "occupy"]
assert rows[0]["started_utc_ms"] >= rows[1]["finished_utc_ms"]
print("bundle cap 1, deferred work and misfire grace")

# The first periodic tick is more than half a second after these deadlines.
due = time.time_ns() // 1_000_000 + 400
write(dict(jobs=[
    dict(once("deadline-once", ["/bin/true"]), schedule=dict(type="OneShot", at_utc_ms=due)),
    dict(fast, schedule=dict(type="Interval", every_ms=5000, anchor_utc_ms=due)),
]))
subprocess.check_output(daemon("deadline", "--for-ms", "1050", tick=1600), timeout=3)
rows = query("deadline")
assert len(rows) == 2 and {r["job_id"] for r in rows} == {"fast", "deadline-once"}
assert all(r["state"] == "Succeeded" and r["intended_utc_ms"] == due
           and 0 <= r["started_utc_ms"] - due < 500 for r in rows), rows
print("one-shot and interval dispatch before the periodic tick")

# Check precedence by exit status. Try to leak both values through both
# streams, including a malformed file and a failed spawn.
private = Path("private.env")
private.write_text("# comment\n\nexport FIRST='file-one'\nSECOND=old\nTHIRD=old\n")
second = Path("second.env")
second.write_text('SECOND="file-two"\nTHIRD=file-three\n')
second.chmod(0o400)
secrets = (b"file-one", b"file-two", b"file-three", b"static-value", b"malformed-value")
def clean(data):
    assert all(value not in data for value in secrets)

job = once("env", ["/bin/sh", "-c", 'env; env >&2; test "$FIRST:$SECOND:$THIRD:$FOURTH" = file-one:file-two:static-value:host'],
           env_allowlist=["FIRST", "FOURTH"], env_file=[str(private), str(second)], env={"THIRD": "static-value"})
os.environ.update(FIRST="host", FOURTH="host")
for argv in (job["argv"], ["/missing-test-program"]):
    write(dict(job, argv=argv))
    result = subprocess.run([binary, "run", "spec.json", "--state-dir", "env", "--job", "env", "--json"],
                            capture_output=True, timeout=3)
    clean(result.stdout + result.stderr)
    assert result.returncode == (0 if argv == job["argv"] else 1)
    for item in Path("env").iterdir():
        clean(item.read_bytes())
    for action in ["status", "logs"]:
        clean(json.dumps(query("env", action)).encode())
Path("link.env").symlink_to(private)
os.mkfifo("fifo.env")
for name, content, mode in [("loose", "A=file-one", 0o644), ("bad", "A=x\nmalformed-value", 0o600),
                            ("exec", "A=file-one", 0o700), ("sgid", "A=file-one", 0o2600), ("suid", "A=file-one", 0o4600),
                            ("nul", "A=file-one\0", 0o600), ("big", "A=" + "x"*65535, 0o600)]:
    Path(name).write_text(content)
    Path(name).chmod(mode)
for path in ["exec", "sgid", "suid", "loose", "bad", "nul", "big", "link.env", "fifo.env", ".", "/dev/null", "missing.env"]:
    write(dict(jobs=[fast, dict(job, env_file=path)]))
    result = subprocess.run([binary, "validate", "spec.json", "--json"], capture_output=True, timeout=2)
    clean(result.stdout + result.stderr)
    assert result.returncode == 1, path
    diagnostic, = json.loads(result.stdout)["diagnostics"]
    assert diagnostic["field"] == "env_file" and diagnostic["job_id"] == job["id"], path
print("environment precedence, private files, invalid inputs and output suppression")

# Wait for committed state and observable effects before delivering signals.
heartbeat = dict(fast, argv=["/bin/echo", "before"])
removed = dict(fast, id="removed")
write(dict(jobs=[slow, heartbeat, removed]))
with subprocess.Popen(daemon("reload"), stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
    try:
        wait(proc, lambda: Path("reload/commit").exists() and
             any(r["job_id"] == "removed" for r in query("reload")))
        Path("spec.json").write_text('{"jobs":[{"env":{"A":"malformed-value"}}]}')
        proc.send_signal(signal.SIGHUP)
        import select
        assert select.select([proc.stderr], [], [], 2)[0]
        error = proc.stderr.readline()
        clean(error)
        assert json.loads(error)["event"] == "reload"
        previous = max(r["attempt_id"] for r in query("reload"))
        wait(proc, lambda: any(r["attempt_id"] > previous and r["stdout_preview"] == "before\n" for r in query("reload")))
        write(dict(jobs=[dict(heartbeat, argv=["/bin/echo", "after"]), once("new", ["/bin/true"])]))
        proc.send_signal(signal.SIGHUP)
        wait(proc, lambda: any(r["job_id"] == "new" for r in query("reload")))
        wait(proc, lambda: any(r["stdout_preview"] == "after\n" for r in query("reload")))
        wait(proc, lambda: any(r["job_id"] == "slow" and r["state"] == "Succeeded" for r in query("reload")))
        proc.terminate()
        out, err = proc.communicate(timeout=3)
        assert proc.returncode == 0 and not err
    finally:
        if proc.poll() is None:
            proc.kill()
rows = query("reload")
added = next(r for r in rows if r["job_id"] == "new")
assert next(r for r in rows if r["job_id"] == "slow")["finished_utc_ms"] > added["started_utc_ms"]
assert not any(r["job_id"] == "removed" and r["attempt_id"] > added["attempt_id"] for r in rows)
assert len({r["occurrence_id"] for r in rows}) == len(rows)
print("SIGHUP invalid kept prior plan; valid added, updated, removed; in-flight child completed")

def history():
    yield {"Watermark": dict(key="history@r1", through=10010)}
    for i in range(1, 10011):
        row = dict(attempt_id=i, job_id="history", occurrence_id=f"history@r1@{i}", revision=1,
                   intended_utc_ms=i, state="Claimed")
        yield {"Transition": {"0": row}}
        yield {"Transition": {"0": dict(row, state="Succeeded", exit_code=0, finished_utc_ms=i+1)}}

seed("manual", history())
write(fast)
subprocess.check_output([binary, "run", "spec.json", "--job", "fast", "--state-dir", "manual"], timeout=10)
assert query("manual", "status")["counts"]["Succeeded"] == 10011
print("manual run preserved all 10010 prior attempts")

before = seed("history", history())
write(dict(fast, enabled=False))
startup = daemon("history", "--for-ms", "1")
first = json.loads(subprocess.check_output(startup, timeout=10))
assert first["counts"]["Succeeded"] == 5000 and first["watermarks"]["history@r1"] == 10010
after = sum(p.stat().st_size for p in Path("history").glob("journal*"))
assert after < before
print(f"10010 → 5000 terminal, {before} → {after} journal bytes")
for action in ("startup", "status", "logs"):
    cmd = startup if action == "startup" else [binary, action, "--state-dir", "history", "--json"]
    samples = []
    for _ in range(9):
        t = time.perf_counter_ns()
        data = subprocess.check_output(cmd, timeout=3)
        samples.append((time.perf_counter_ns() - t) / 1e6)
        body = json.loads(data)
        if action == "logs":
            assert len(body) == 20 and body[0]["attempt_id"] == 10010
        else:
            assert body["counts"]["Succeeded"] == 5000
    print(f"compacted {action} median {median(samples):.3f} ms (9 launches)")
    assert median(samples) < 20, samples
retained = json.loads(subprocess.check_output(startup + ["--retain-attempts", "10"], timeout=4))
assert retained["counts"]["Succeeded"] == 10 and len(query("history")) == 10
PY
