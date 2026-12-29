"""Minimal synthetic interval poller; no integration with host schedulers."""
import json
import os
import subprocess
import sys
import time


def wall():
    return time.time_ns() // 1_000_000


def dispatch(job):
    child = subprocess.Popen(job["argv"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, env={})
    started = wall()
    child.communicate()
    assert child.returncode == 0
    return started


def recover():
    # Synthetic comparator only: last JSON row wins, no lock or torn-tail repair.
    with open("poll.log", "r+") as log:
        latest = {}
        for line in log:
            item = json.loads(line)
            latest[item["attempt_id"]] = item
        for item in latest.values():
            if item["state"] in ("Claimed", "Running"):
                item["state"] = "Unknown"
                log.write(json.dumps(item) + "\n")
        log.flush()
        os.fsync(log)
        print(sum(item["state"] == "Unknown" for item in latest.values()))


def main():
    command = sys.argv[1]
    if command == "--version":
        print("synthetic poller 1")
        return
    if command == "recover":
        recover()
        return
    with open(sys.argv[2]) as source:
        job = json.load(source)
    schedule = job["schedule"]
    assert job["id"] and job["revision"] > 0 and job["argv"] == ["/bin/true"]
    assert schedule["type"] == "Interval" and schedule["every_ms"] > 0
    if command == "validate":
        print("valid")
    elif command == "run":
        print(dispatch(job))
    elif command == "daemon":
        due = schedule["anchor_utc_ms"]
        tick = int(sys.argv[3]) / 1000
        wake = time.monotonic()
        end = wake + int(sys.argv[4]) / 1000
        samples = []
        while time.monotonic() < end:
            if wall() >= due:
                samples.append(dispatch(job) - due)
                due += schedule["every_ms"]
            wake += tick
            time.sleep(max(0, min(wake, end) - time.monotonic()))
        print(json.dumps(samples))


if __name__ == "__main__":
    main()
