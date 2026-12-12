"""Local storage primitives shared by the router commands."""

import json
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EFFORTS = ("low", "medium", "high", "xhigh", "max", "ultra")
STATES = {"available", "announced", "rolling_out", "unavailable", "deprecated", "retired", "unknown"}
SPEEDS = {"standard", "fast", "ultrafast"}


def now():
    return datetime.now(timezone.utc)


def load(path):
    return json.loads((ROOT / path).read_text())


def atomic(path, content):
    path = ROOT / path
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            os.chmod(temp, mode)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def save(path, data):
    atomic(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


@contextmanager
def lock(path):
    """OS releases the lock on exit, including interruption or crash."""
    with (ROOT / path).open("a+b") as stream:
        if os.name == "nt":
            import msvcrt
            stream.seek(0)
            if not stream.read(1):
                stream.write(b"\0")
                stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def journal(name, record):
    limit = load("config.json")["log_entries"]
    path = ROOT / "logs" / (name + ".jsonl")
    with lock("logs/" + name + ".lock"):
        lines = path.read_text().splitlines() if path.exists() else []
        lines.append(json.dumps({"at": now().isoformat(), **record}))
        atomic(path, "\n".join(lines[-limit:]) + "\n")


def estimate(text):
    """Conservative planning approximation for these short English files."""
    return (len(text.encode()) + 2) // 3
