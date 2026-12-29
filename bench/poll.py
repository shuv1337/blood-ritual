"""Python reference CLI for the benchmark workloads."""
import sys


def main():
    if sys.argv[1:] == ["--version"]:
        print(f"python reference {sys.version.split()[0]}")
        return

    import argparse
    from itertools import islice
    import json

    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("validate", "next", "status", "logs", "run", "daemon"))
    parser.add_argument("spec", nargs="?")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--state-dir")
    parser.add_argument("--job")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--from", type=int, dest="start")
    parser.add_argument("--count", type=int)
    parser.add_argument("--tick-ms", type=int, default=1000)
    parser.add_argument("--for-ms", type=int)
    opts = parser.parse_args()

    if opts.action in ("status", "logs"):
        from journal import store

        with store(opts.state_dir, writer=False) as journal:
            if opts.action == "status":
                result = journal.status()
            else:
                rows = (r for r in reversed(journal.rows.values())
                        if not opts.job or r["job_id"] == opts.job)
                result = list(islice(rows, opts.limit))
    else:
        from workload import next_slots, read_plans

        try:
            plans, capacity = read_plans(opts.spec)
        except (ValueError, TypeError, KeyError) as error:
            print(json.dumps(dict(ok=False, diagnostics=[str(error)])))
            return 1
        if opts.action == "validate":
            result = dict(ok=True, jobs=len(plans), diagnostics=[], events=[])
        elif opts.action == "next":
            events = []
            for plan in plans:
                job = plan[0]
                for ms in islice(next_slots(plan, opts.start), opts.count):
                    identity = dict(job_id=job["id"], schedule_revision=job["revision"],
                                    intended_instant_utc_ms=ms)
                    events.append(dict(id=identity, outcome="Scheduled",
                                       wall_utc_ms=opts.start, monotonic_ms=0))
            events.sort(key=lambda e: (e["id"]["intended_instant_utc_ms"], e["id"]["job_id"]))
            result = dict(ok=True, jobs=len(plans), diagnostics=[], events=events)
        else:
            from journal import store, wall

            with store(opts.state_dir, writer=True) as journal:
                if opts.action == "run":
                    job, = (p[0] for p in plans if p[0]["id"] == opts.job and p[0].get("enabled", True))
                    row, child = start(journal, job, wall(), scheduled=False)
                    result = finish(journal, row, child)
                else:
                    serve(journal, plans, capacity, opts.tick_ms, opts.for_ms)
                    result = journal.status()
    print(json.dumps(result, separators=(",", ":"), ensure_ascii=False))
    return 0 if opts.action != "run" or result["state"] == "Succeeded" else 1


def start(journal, job, intended, scheduled):
    import subprocess

    from journal import attempt, wall

    row = attempt(journal.next_id(), job["id"], job["revision"], intended)
    if row["occurrence_id"] in journal.keys:
        raise ValueError("occurrence already claimed")
    journal.transition(row, scheduled=scheduled)
    child = subprocess.Popen(job["argv"], env={}, start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    row = dict(row, state="Running", pid=child.pid, started_utc_ms=wall())
    try:
        journal.transition(row)
    except BaseException:
        child.kill()
        child.communicate()
        raise
    return row, child


def finish(journal, row, child):
    from journal import wall

    out, err = child.communicate()
    code = child.returncode
    row = dict(row, state="Succeeded" if code == 0 else "Failed",
               finished_utc_ms=wall(), exit_code=code if code >= 0 else None,
               signal=-code if code < 0 else None,
               stdout_preview=out[:4096].decode(errors="replace"),
               stderr_preview=err[:4096].decode(errors="replace"),
               stdout_truncated=len(out) > 4096, stderr_truncated=len(err) > 4096)
    journal.transition(row)
    return row


def serve(journal, plans, capacity, tick, duration):
    """Schedule the benchmark's short, quiet children, with one slot per job."""
    import time

    from journal import wall
    from workload import LIMIT, calendar_slots, next_slots

    def monotonic():
        return time.monotonic_ns() // 1_000_000

    next_tick = monotonic()
    until = next_tick + duration
    now = wall()
    cursors = []
    for plan in plans:
        job, schedule = plan[0], plan[0]["schedule"]
        if not job.get("enabled", True):
            continue
        key = f'{job["id"]}@r{job["revision"]}'
        through = journal.watermarks.get(key, min(now, schedule.get("at_utc_ms", now)) - 1)
        journal.advance(key, through)
        cursors.append([plan, key, through, -LIMIT, False])
    active = []
    try:
        while True:
            freed = False
            for index in range(len(active) - 1, -1, -1):
                row, child = active[index]
                if child.poll() is not None:
                    finish(journal, row, child)
                    active.pop(index)
                    freed = True
            mono, now = monotonic(), wall()
            if mono >= until:
                if active:
                    raise RuntimeError("benchmark children must exit before daemon deadline")
                return
            tick_due = mono >= next_tick
            deadline_due = any(due <= now and not deferred for _, _, _, due, deferred in cursors)
            if tick_due or deadline_due or freed:
                for cursor in cursors:
                    plan, key, through, due, deferred = cursor
                    job = plan[0]
                    if not (tick_due or deadline_due or deferred):
                        continue
                    now = wall()
                    if now <= through:
                        continue
                    schedule = job["schedule"]
                    if schedule["type"] == "Interval":
                        through = max(through, now - schedule["every_ms"])
                    if schedule["type"] == "Cron":
                        slots = (ms for ms, skipped in calendar_slots(plan, through, now) if not skipped)
                        latest = max(slots, default=None)
                    else:
                        next_match = next(next_slots(plan, through), LIMIT + 1)
                        latest = next_match if next_match <= now else None
                    deferred = False
                    through = now
                    if latest is not None:
                        lateness = wall() - latest
                        if job.get("catch_up") == "Latest" or lateness < tick:
                            if not any(row["job_id"] == job["id"] for row, _ in active):
                                if len(active) >= capacity:
                                    through, deferred = latest - 1, True
                                else:
                                    active.append(start(journal, job, latest, scheduled=True))
                        journal.advance(key, through)
                    if due <= through:
                        due = next(next_slots(plan, through), LIMIT + 1)
                    cursor[2:] = through, due, deferred
                if tick_due or deadline_due:
                    next_tick = mono + tick
            due = min((due for _, _, _, due, deferred in cursors if not deferred), default=LIMIT + 1)
            delay = min(next_tick - monotonic(), until - monotonic(), due - wall())
            time.sleep(max(0, min(delay, 2) if active else delay) / 1000)
    finally:
        for _, child in active:
            if child.poll() is None:
                child.kill()
            child.communicate()


if __name__ == "__main__":
    sys.exit(main())
