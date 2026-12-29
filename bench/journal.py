"""Reference journal for controlled benchmark fixtures; not a production writer."""
from contextlib import ExitStack, contextmanager
import fcntl
import json
import os
from pathlib import Path
import stat
import time
import zlib

HEADER = b"ritual-journal-v1\n"
MARKER_V2 = b"ritual-v2\t"
STATES = ("Claimed", "Running", "Succeeded", "Failed", "TimedOut", "Cancelled", "Unknown")
UNFINISHED = ("Claimed", "Running")


def wall():
    return time.time_ns() // 1_000_000


def encode(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()


def checksum(data):
    return str(zlib.crc32(data)).encode()


def frame(offset, record):
    body = str(offset).encode() + b"\t" + encode(record)
    return checksum(body) + b"\t" + body + b"\n"


def unframe(line):
    crc, body = line.split(b"\t", 1)
    offset, value = body.split(b"\t", 1)
    if not line.endswith(b"\n") or crc != checksum(body[:-1]):
        raise ValueError("invalid journal frame")
    return int(offset), json.loads(value)


class Packed:
    """Read the pinned bind.Pack layout for Ritual's v2 snapshot."""
    def __init__(self, data):
        self.data = data
        self.offset = 0

    def byte(self):
        value = self.data[self.offset]
        self.offset += 1
        return value

    def uint(self):
        value = 0
        for shift in range(0, 64, 7):
            byte = self.byte()
            if shift == 63 and byte > 1:
                break
            value |= (byte & 127) << shift
            if byte < 128:
                if byte or shift == 0:
                    return value
                break
        raise ValueError("invalid packed integer")

    def sint(self):
        value = self.uint()
        return (value >> 1) ^ -(value & 1)

    def text(self):
        size = self.uint()
        end = self.offset + size
        if end > len(self.data):
            raise ValueError("short packed string")
        value = self.data[self.offset:end].decode()
        self.offset = end
        return value

    def flag(self):
        value = self.byte()
        if value > 1:
            raise ValueError("invalid packed tag")
        return bool(value)

    def option(self, read):
        return read() if self.flag() else None

    def attempt(self):
        return dict(attempt_id=self.uint(), occurrence_id=self.text(), job_id=self.text(),
                    revision=self.uint(), intended_utc_ms=self.sint(), state=STATES[self.uint()],
                    pid=self.option(self.uint), started_utc_ms=self.option(self.sint),
                    finished_utc_ms=self.option(self.sint), exit_code=self.option(self.byte),
                    signal=self.option(self.byte), stdout_preview=self.text(), stderr_preview=self.text(),
                    stdout_truncated=self.flag(), stderr_truncated=self.flag())


def read_marker(path):
    with open_file(path, "rb") as source:
        marker = source.read()
    if not marker.startswith(MARKER_V2):
        return 0, 0, 0, marker
    crc, body = marker[len(MARKER_V2):].split(b"\t", 1)
    if not body.endswith(b"\n") or crc != checksum(body[:-1]):
        raise ValueError("invalid v2 marker")
    envelope = json.loads(body)
    base = envelope["base"]
    if base["generation"] <= 0 or base["size"] <= 0:
        raise ValueError("invalid snapshot base")
    return base["generation"], base["size"], base["crc"], envelope["tip"].encode()


def open_file(path, mode):
    return open(path, mode, buffering=0,
                opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW, 0o600))


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(path, data):
    temp = path.with_name(f".{path.name}.blood-tmp-python")
    with open_file(temp, "xb") as target:
        if target.write(data) != len(data):
            raise OSError("short write")
        os.fsync(target.fileno())
    os.replace(temp, path)
    sync_directory(path.parent)


@contextmanager
def store(directory, writer):
    path = Path(directory)
    if writer:
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            pass
        else:
            sync_directory(path.parent)
    mode = path.lstat().st_mode
    if not stat.S_ISDIR(mode) or mode & 0o077:
        raise ValueError("use a private state directory")
    with ExitStack() as stack:
        lock_path = path / "daemon.lock"
        active_pid = None
        if writer:
            fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            stack.callback(os.close, fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for item in path.iterdir():
                if item.name.startswith((".commit.blood-tmp-", ".journal.blood-tmp-")) and item.is_file():
                    item.unlink()
            os.ftruncate(fd, 0)
            os.write(fd, f"{os.getpid()}\n".encode())
            if not (path / "commit").exists():
                if (path / "journal").exists():
                    with open_file(path / "journal", "rb") as source:
                        if source.read(len(HEADER) + 1) != HEADER:
                            raise ValueError("cannot initialize a nonempty journal")
                publish(path / "journal", HEADER)
                publish(path / "commit", HEADER)
        else:
            try:
                with open_file(lock_path, "rb") as lock:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
                    except BlockingIOError:
                        pid = lock.read(32).strip()
                        active_pid = int(pid) if pid.isdigit() else None
                    else:
                        fcntl.flock(lock, fcntl.LOCK_UN)
            except FileNotFoundError:
                pass
        journal = Journal(path, writer, active_pid)
        if writer:
            for row in list(journal.rows.values()):
                if row["state"] in UNFINISHED:
                    journal.transition(dict(row, state="Unknown", finished_utc_ms=wall()))
        yield journal


class Journal:
    def __init__(self, path, writer, active_pid):
        self.path = path
        self.active_pid = active_pid
        self.rows = {}
        self.keys = set()
        self.watermarks = {}
        marker = path / "commit"
        while True:
            generation, size, crc, tip = read_marker(marker)
            self.journal = path / ("journal.next" if generation % 2 else "journal")
            try:
                journal_file = open_file(self.journal, "r+b" if writer else "rb")
            except FileNotFoundError:
                if not writer and read_marker(marker)[0] != generation:
                    continue
                raise
            with journal_file as source:
                if not writer and read_marker(marker)[0] != generation:
                    continue
                if writer and generation:
                    raise ValueError("reference writer only uses the v1 journal")
                if size:
                    snapshot = source.read(size)
                    if len(snapshot) != size:
                        raise ValueError("short packed snapshot")
                    self.load_snapshot(snapshot, generation, crc)
                cut = 0 if tip == HEADER else unframe(tip)[0] if tip else size
                if cut < size or (not generation and tip != HEADER and cut < len(HEADER)):
                    raise ValueError("invalid journal cut")
                prefix = source.read(cut - size)
                if len(prefix) != cut - size:
                    raise ValueError("short committed prefix")
                self.end = cut + len(tip)
                self.replay(prefix + tip, size)
                if writer:
                    original_tip = source.read(len(tip))
                    if original_tip != tip or os.fstat(source.fileno()).st_size != self.end:
                        source.seek(cut)
                        if source.write(tip) != len(tip):
                            raise OSError("short repair write")
                        source.truncate(self.end)
                        os.fsync(source.fileno())
                break

    def load_snapshot(self, data, generation, crc):
        packed = Packed(data)
        if zlib.crc32(data) != crc or packed.uint() != generation:
            raise ValueError("invalid packed snapshot")
        for _ in range(packed.uint()):
            key, through = packed.text(), packed.sint()
            self.watermarks[key] = through
        last = 0
        for _ in range(packed.uint()):
            row = packed.attempt()
            attempt, key = row["attempt_id"], row["occurrence_id"]
            if attempt <= last or key in self.keys:
                raise ValueError("duplicate or out-of-order snapshot attempt")
            self.rows[attempt] = row
            self.keys.add(key)
            last = attempt
        if packed.offset != len(data):
            raise ValueError("trailing bytes in packed snapshot")

    def replay(self, data, offset):
        if offset == 0:
            if not data.startswith(HEADER):
                raise ValueError("missing journal header")
            offset = len(HEADER)
            data = data[offset:]
        for line in data.splitlines(keepends=True):
            at, record = unframe(line)
            if at != offset:
                raise ValueError("wrong frame offset")
            self.apply(record)
            offset += len(line)

    def apply(self, record):
        (kind, payload), = record.items()
        if kind == "Watermark":
            self.watermarks[payload["key"]] = payload["through"]
            return
        if kind not in ("Transition", "Scheduled"):
            raise ValueError("unknown record")
        row = payload["0"]
        attempt, key = row["attempt_id"], row["occurrence_id"]
        if row["state"] not in STATES or (kind == "Scheduled" and row["state"] != "Claimed"):
            raise ValueError("invalid state")
        if row["state"] == "Claimed":
            if attempt != self.next_id() or key in self.keys:
                raise ValueError("duplicate or out-of-order claim")
            self.keys.add(key)
            if kind == "Scheduled":
                self.watermarks[revision_key(row)] = row["intended_utc_ms"]
        else:
            old = self.rows[attempt]
            if old["state"] not in UNFINISHED or old["occurrence_id"] != key:
                raise ValueError("invalid transition")
        self.rows[attempt] = row

    def next_id(self):
        return next(reversed(self.rows), 0) + 1

    def commit(self, record):
        line = frame(self.end, record)
        with open_file(self.journal, "r+b") as journal_file:
            if os.pwrite(journal_file.fileno(), line, self.end) != len(line):
                raise OSError("short append")
            os.fsync(journal_file.fileno())
            publish(self.path / "commit", line)
        self.end += len(line)
        self.apply(record)

    def transition(self, row, scheduled=False):
        self.commit({"Scheduled" if scheduled else "Transition": {"0": row}})

    def advance(self, key, through):
        if key not in self.watermarks or self.watermarks[key] < through:
            self.commit({"Watermark": dict(key=key, through=through)})

    def status(self):
        counts = dict.fromkeys(STATES, 0)
        for row in self.rows.values():
            counts[row["state"]] += 1
        return dict(schema=1, writer_active=self.active_pid is not None, writer_pid=self.active_pid,
                    watermarks=self.watermarks, counts=counts)


def revision_key(row):
    return f'{row["job_id"]}@r{row["revision"]}'


def attempt(number, job, revision, intended):
    return dict(attempt_id=number, occurrence_id=f"{job}@r{revision}@{intended}", job_id=job,
                revision=revision, intended_utc_ms=intended, state="Claimed", pid=None,
                started_utc_ms=None, finished_utc_ms=None, exit_code=None, signal=None,
                stdout_preview="", stderr_preview="", stdout_truncated=False, stderr_truncated=False)
