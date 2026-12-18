"""Save benchmark replies as they arrive, independently of stdout."""

import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path


DEFAULT_ROOT = Path(__file__).with_name("runs")


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def process_start(pid):
    """Distinguish a live run from a recycled PID on Linux or macOS."""
    if sys.platform == "darwin":
        try:
            info = subprocess.check_output(
                ["/bin/ps", "-p", str(pid), "-o", "state=", "-o", "lstart="],
                text=True, stderr=subprocess.DEVNULL, timeout=2, env={"LC_ALL": "C", "TZ": "UTC"},
            )
            state, started = info.strip().split(maxsplit=1)
            return None if state.startswith("Z") else started
        except (ValueError, OSError, subprocess.SubprocessError):
            return None
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        fields = stat.rsplit(")", 1)[1].split()
        return fields[19] if fields[0] != "Z" else None
    except (OSError, IndexError):
        return None


class RunLog:
    def __init__(self, root, kind, metadata):
        root = Path(root).resolve()
        root.mkdir(parents=True, exist_ok=True)
        now = datetime.now(timezone.utc)
        stamp = now.strftime("%Y%m%dT%H%M%SZ")
        self.path = Path(tempfile.mkdtemp(prefix=f"{kind}-{stamp}-", dir=root))
        self.write_json("manifest.json", {
            "kind": kind, "started_at": now.isoformat(), "pid": os.getpid(),
            "process_start": process_start(os.getpid()), **metadata,
        })
        self.finished = False

    def __enter__(self):
        return self

    def __exit__(self, error_type, error, _traceback):
        if error_type is None:
            self.finish("finished")
        else:
            try:
                self.finish("interrupted" if isinstance(error, KeyboardInterrupt) else "failed", str(error))
            except OSError:
                pass  # Keep the original run failure if the log cannot be written.

    def event(self, event, **fields):
        self.append("events.jsonl", {"event": event, "time": timestamp(), **fields})

    def response(self, **fields):
        record = {**fields, "received_at": timestamp()}
        self.append("responses.jsonl", record)
        return record

    def finish(self, status, reason=None):
        if not self.finished:
            self.write_json("status.json", {"status": status, "reason": reason, "time": timestamp()})
            self.finished = True

    def append(self, filename, record):
        line = json.dumps(record, ensure_ascii=False) + "\n"
        with (self.path / filename).open("a", encoding="utf-8") as target:
            target.write(line)
            target.flush()
            os.fsync(target.fileno())

    def write_json(self, filename, record):
        destination = self.path / filename
        temporary = destination.with_suffix(".tmp")
        with temporary.open("x", encoding="utf-8") as target:
            json.dump(record, target, indent=2, ensure_ascii=False)
            target.write("\n")
            target.flush()
            os.fsync(target.fileno())
        temporary.replace(destination)
