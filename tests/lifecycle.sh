#!/usr/bin/env bash
# Process-level companion to the Blood tests. Signal only our own Popen child.
set -euo pipefail
umask 077
dir=$(mktemp -d /mnt/data/tmp/blood-ritual-test-XXXXXXXX)
cleanup() {
    [[ "$(realpath -m "${dir:?}")" == /mnt/data/tmp/blood-ritual-test-* ]] &&
        rm -rf -- "${dir:?}"
}
trap cleanup EXIT
cd "${dir:?}"
export TMPDIR="$dir" RITUAL_TEST_SECRET=hidden
python3 -IB - <<'PY'
import json
import os
from pathlib import Path
import signal
import subprocess
import time

binary = "/mnt/data/build/blood-ritual/ritual"
for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
    state = Path(sig.name)
    job = dict(id="once", revision=1, catch_up="Latest", cwd=os.getcwd(),
               schedule=dict(type="OneShot", at_utc_ms=0),
               argv=["/bin/sh", "-c", f'test -z "$RITUAL_TEST_SECRET" && echo ran >> {sig.name}.calls; exec /bin/sleep 2'])
    Path("spec.json").write_text(json.dumps(job))
    flags = ["--state-dir", str(state), "--json"]
    daemon = [binary, "daemon", "spec.json", "--tick-ms", "10", *flags]
    calls = Path(f"{sig.name}.calls")
    with subprocess.Popen(daemon, stdout=subprocess.PIPE) as proc:
        try:
            end = time.monotonic() + 5
            while not (calls.exists() and b'"Running"' in (state / "commit").read_bytes()):
                assert proc.poll() is None and time.monotonic() < end
                time.sleep(.01)
            live = json.loads(subprocess.check_output([binary, "status", *flags]))
            assert live["writer_pid"] == proc.pid and live["counts"]["Running"] == 1
            duplicate = subprocess.run(daemon, timeout=1, capture_output=True)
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
        assert not idle["writer_active"] and idle["counts"]["Running"] == 1
        assert json.loads(subprocess.check_output([binary, "logs", *flags]))[0]["state"] == "Running"
        assert snapshot == {p: p.read_bytes() for p in state.iterdir()}
    report = json.loads(subprocess.check_output(daemon + ["--for-ms", "100"], timeout=3))
    expected = "Unknown" if sig == signal.SIGKILL else "Cancelled"
    assert report["counts"][expected] == 1
    rows = json.loads(subprocess.check_output([binary, "logs", *flags]))
    assert len(rows) == 1 and rows[0]["state"] == expected and calls.read_text() == "ran\n"
    print(sig.name, expected, "no replay")
PY
