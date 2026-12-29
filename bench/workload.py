"""Strict validation and zoneinfo scheduling for the benchmark's spec profile."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo

LIMIT = 9_223_372_036_854
UTC = timezone.utc
DAY = timedelta(days=1)
MACROS = {
    "@hourly": "0 * * * *", "@daily": "0 0 * * *", "@weekly": "0 0 * * 0",
    "@monthly": "0 0 1 * *", "@yearly": "0 0 1 1 *", "@annually": "0 0 1 1 *",
}


def require(condition, field):
    if not condition:
        raise ValueError(field)


def integer(value, low=1, high=2**64 - 1):
    return type(value) is int and low <= value <= high


def fields(value, required, optional=()):
    require(type(value) is dict and set(required) <= value.keys()
            and value.keys() <= set(required) | set(optional), "schema")


def cron_field(text, low, high, names):
    def parse_value(value):
        if value in names:
            return low + names.index(value)
        require(re.fullmatch(r"[0-9]+", value), "cron value")
        number = int(value)
        require(low <= number <= high, "cron range")
        return number

    result = set()
    for part in text.split(","):
        base, slash, stride = part.partition("/")
        if slash:
            require(re.fullmatch(r"[0-9]+", stride) and integer(int(stride)), "cron step")
        step = int(stride) if slash else 1
        start, end = low, high
        if base != "*":
            first, dash, last = base.partition("-")
            require(dash or not slash, "cron step requires a range")
            start = parse_value(first)
            end = (7 if high == 7 and last == "SUN" and start > 0
                   else parse_value(last) if dash else start)
            require(start <= end, "cron reversed range")
        result.update(0 if high == 7 and n == 7 else n for n in range(start, end + 1, step))
    return sorted(result)


def cron(expression):
    require(type(expression) is str, "cron expression")
    parts = MACROS.get(expression.strip(), expression.upper()).split()
    require(len(parts) == 5, "five cron fields")
    limits = [(0, 59, ()), (0, 23, ()), (1, 31, ()),
              (1, 12, "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()),
              (0, 7, "SUN MON TUE WED THU FRI SAT".split())]
    return [cron_field(part, *limit) for part, limit in zip(parts, limits)], (
        parts[2] != "*" and parts[4] != "*"
    )


def read_plans(path):
    root = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(root, dict) and "jobs" in root:
        fields(root, ("jobs",), ("max_concurrent",))
        jobs = root["jobs"]
        capacity = root.get("max_concurrent", 8)
    else:
        jobs, capacity = [root], 8
    require(type(jobs) is list and jobs and integer(capacity), "jobs and capacity")
    seen = set()
    plans = []
    for job in jobs:
        fields(job, ("id", "revision", "argv", "schedule"),
               ("enabled", "timezone", "catch_up", "dst_gap", "dst_fold"))
        name, argv, schedule = job["id"], job["argv"], job["schedule"]
        require(type(name) is str and re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", name)
                and name not in seen, "id")
        seen.add(name)
        require(integer(job["revision"]), "revision")
        require(type(argv) is list and argv and all(type(s) is str and "\0" not in s for s in argv)
                and argv[0].strip(), "argv")
        require(type(job.get("enabled", True)) is bool, "enabled")
        require(job.get("catch_up", "Skip") in ("Skip", "Latest"), "catch_up")
        require(job.get("dst_gap", "Skip") in ("Skip", "ShiftForward"), "dst_gap")
        require(job.get("dst_fold", "First") in ("First", "Second", "Both"), "dst_fold")
        zone_name = job.get("timezone", "UTC")
        require(type(zone_name) is str, "timezone")
        zone = UTC if zone_name == "UTC" else ZoneInfo(zone_name)
        kind = schedule.get("type") if type(schedule) is dict else None
        if kind == "Cron":
            fields(schedule, ("type", "expression"))
            parsed = cron(schedule["expression"])
        elif kind == "Interval":
            fields(schedule, ("type", "every_ms"), ("anchor_utc_ms",))
            require(integer(schedule["every_ms"]) and
                    integer(schedule.get("anchor_utc_ms", 0), -LIMIT, LIMIT), "interval")
            parsed = None
        else:
            fields(schedule, ("type", "at_utc_ms"))
            require(kind == "OneShot" and integer(schedule["at_utc_ms"], -LIMIT, LIMIT), "one-shot")
            parsed = None
        plans.append((job, zone, parsed))
    return plans, capacity


def epoch_ms(instant):
    return int(instant.timestamp()) * 1000


def calendar_slots(plan, after, through):
    """Generate in UTC order, including the skipped-gap slots used by daemon scans."""
    job, zone, (parts, union_days) = plan
    minutes, hours, days, months, weekdays = parts
    date = datetime.fromtimestamp(after // 1000, UTC).date() - DAY
    # Include adjacent local dates and match Ritual's bounded calendar search.
    end = datetime.fromtimestamp(through // 1000, UTC).date() + DAY
    until = min(end, date + 3300 * DAY)
    pending = {}
    while date <= until:
        dom, dow = date.day in days, (date.weekday() + 1) % 7 in weekdays
        if date.month in months and ((dom or dow) if union_days else (dom and dow)):
            for hour in hours:
                for minute in minutes:
                    local = datetime(date.year, date.month, date.day, hour, minute)
                    first, second = (local.replace(tzinfo=zone, fold=fold).astimezone(UTC)
                                     for fold in (0, 1))
                    if first == second:
                        matches = [(first, False)]
                    elif first.astimezone(zone).replace(tzinfo=None) != local:
                        matches = [(first, job.get("dst_gap", "Skip") == "Skip")]
                    else:
                        fold = job.get("dst_fold", "First")
                        matches = [(instant, False) for instant, side in
                                   ((first, "First"), (second, "Second")) if fold in (side, "Both")]
                    for instant, skipped in matches:
                        ms = epoch_ms(instant)
                        if after < ms <= through:
                            pending[ms] = pending.get(ms, True) and skipped
        # The UTC offset is less than one day; no next local date can precede this cut.
        cut = epoch_ms(datetime(date.year, date.month, date.day, tzinfo=UTC))
        for ms in sorted(ms for ms in pending if ms < cut):
            yield ms, pending.pop(ms)
        date += DAY
    yield from sorted(pending.items())


def next_slots(plan, after):
    job = plan[0]
    if not job.get("enabled", True):
        return
    schedule = job["schedule"]
    kind = schedule["type"]
    if kind == "Cron":
        yield from (ms for ms, skipped in calendar_slots(plan, after, LIMIT) if not skipped)
    elif kind == "OneShot":
        if after < schedule["at_utc_ms"]:
            yield schedule["at_utc_ms"]
    else:
        anchor, every = schedule.get("anchor_utc_ms", 0), schedule["every_ms"]
        due = anchor if after < anchor else after + every - (after - anchor) % every
        yield from range(due, LIMIT + 1, every)
