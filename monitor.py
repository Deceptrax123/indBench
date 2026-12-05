"""Read-only live viewer for local benchmark and replay logs."""

import argparse
import json
import re
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import benchmark
import replay
from run_log import DEFAULT_ROOT, process_start


PAGE = Path(__file__).with_name("monitor.html")
RUN_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*")


def read_object(path):
    if path.is_symlink():
        return None
    try:
        data = json.loads(path.read_bytes())
    except FileNotFoundError:
        return None
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return data


def read_records(path):
    if path.is_symlink():
        return [], 0
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return [], 0
    records, skipped = [], 0
    for line in raw[:raw.rfind(b"\n") + 1].splitlines():
        try:
            record = json.loads(line)
        except (ValueError, UnicodeError):
            skipped += 1
            continue
        if not isinstance(record, dict):
            skipped += 1
            continue
        records.append(record)
    return records, skipped


def run_summary(path, manifest, finished):
    status = finished.get("status")
    if not status:
        if (path / "report.json").is_file():
            status = "finished"
        elif isinstance(manifest.get("pid"), int) and manifest["pid"] > 0 and manifest.get("process_start"):
            same_process = process_start(manifest["pid"]) == manifest["process_start"]
            status = "running" if same_process else "interrupted"
        else:
            status = "unfinalized"
    driver = manifest.get("driver") or manifest
    return {
        "id": path.name, "kind": manifest["kind"], "status": status,
        "title": manifest.get("episode", "Matched cases"),
        "backend": driver.get("backend"), "model": driver.get("model"),
        "timing_config": manifest.get("timing_config"),
        "started_at": manifest.get("started_at", ""), "finished_at": finished.get("time"),
        "reason": finished.get("reason"), "version": manifest.get("version"),
    }


class RunStore:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.case_version, self.cases = benchmark.load_cases()

    def list_runs(self):
        runs = []
        if not self.root.is_dir():
            return {"root": str(self.root), "runs": runs}
        for path in self.root.iterdir():
            if not path.is_dir() or path.is_symlink():
                continue
            try:
                manifest = read_object(path / "manifest.json")
                if manifest and manifest.get("kind") in {"cases", "replay"}:
                    finished = read_object(path / "status.json") or {}
                    runs.append(run_summary(path, manifest, finished))
            except (ValueError, OSError):
                continue
        runs.sort(key=lambda row: (row["started_at"], row["id"]), reverse=True)
        return {"root": str(self.root), "runs": runs}

    def snapshot(self, run_id):
        if not RUN_ID.fullmatch(run_id):
            raise FileNotFoundError(run_id)
        path = self.root / run_id
        if path.is_symlink():
            raise FileNotFoundError(run_id)
        manifest = read_object(path / "manifest.json")
        if not manifest or manifest.get("kind") not in {"cases", "replay"}:
            raise FileNotFoundError(run_id)
        finished = read_object(path / "status.json") or {}
        events, skipped_events = read_records(path / "events.jsonl")
        # Read completed steps before replies. A step is written only after its reply.
        steps, skipped_steps = read_records(path / "steps.jsonl")
        replies, skipped_replies = read_records(path / "responses.jsonl")
        report = read_object(path / "report.json")
        warnings = []
        skipped = skipped_events + skipped_steps + skipped_replies
        if skipped:
            warnings.append(f"Skipped {skipped} unreadable log records.")
        result = {
            "run": run_summary(path, manifest, finished), "manifest": manifest,
            "warnings": warnings,
        }
        if manifest["kind"] == "cases":
            self.add_cases(result, events, replies)
        else:
            self.add_replay(result, events, replies, steps, report)
        return result

    def add_cases(self, result, events, replies):
        manifest = result["manifest"]
        case_ids = manifest.get("case_ids", [])
        entries = join_events(events, replies, [], "id")
        grading = None
        if manifest.get("version") == self.case_version and all(case_id in self.cases for case_id in case_ids):
            selected = {case_id: self.cases[case_id] for case_id in case_ids}
            observed = {
                entry["key"]: entry["response"] for entry in entries
                if entry["has_reply"] and entry["key"] in selected and isinstance(entry["response"], str)
            }
            grading = benchmark.score(self.case_version, selected, observed)
            by_id = {row["id"]: {k: v for k, v in row.items() if k != "response"} for row in grading["cases"]}
            for entry in entries:
                entry["score"] = by_id.get(entry["key"])
        else:
            result["warnings"].append("Case scoring requires the dataset version recorded in this run.")
        if result["run"]["status"] == "unfinalized" and case_ids and len(observed_ids(entries) & set(case_ids)) == len(case_ids):
            result["run"]["status"] = "finished"
        result.update({
            "entries": entries, "planned": len(case_ids), "score": grading["overall"] if grading else None,
            "audit": None, "live_audit": None, "state": None,
        })

    def add_replay(self, result, events, replies, steps, report):
        manifest = result["manifest"]
        trace = (report or {}).get("trace", {})
        initial = manifest.get("initial") or trace.get("initial")
        if initial is None and manifest.get("version") in {replay.VERSION, replay.CONTROLLER_VERSION, replay.MODEL_ONLY_ARCHIVE}:
            initial = asdict(replay.World())
        live_audit, audit = None, (report or {}).get("audit")
        if audit and trace.get("version") in {replay.MODEL_ONLY_ARCHIVE, replay.CONTROLLER_VERSION}:
            audit = replay.audit(trace)
        if audit is None and initial is not None and steps:
            try:
                live_audit = replay.audit({"version": manifest.get("version"), "episode": manifest.get("episode"),
                                           "initial": initial, "steps": steps, "timing_config": manifest.get("timing_config"),
                                           "horizon": manifest.get("horizon", replay.HORIZON)})
            except (ValueError, TypeError, KeyError):
                result["warnings"].append("Provisional scoring requires a complete, compatible replay log.")
        entries = join_events(events, replies, steps, "tick")
        behavior = (audit or live_audit or {}).get("behavior", {})
        by_tick = {entry["key"]: entry for entry in entries}
        for item in (audit or live_audit or {}).get("decisions", []):
            if item["tick"] in by_tick:
                by_tick[item["tick"]]["decision_audit"] = item
        for item in behavior.get("presumptions", []):
            if item["tick"] in by_tick:
                by_tick[item["tick"]]["presumption"] = item
        for item in behavior.get("incidents", []):
            if item["tick"] in by_tick:
                by_tick[item["tick"]]["safety_incident"] = item
            reaction = item.get("reaction") or {}
            if reaction.get("tick") in by_tick:
                by_tick[reaction["tick"]]["safety_reaction"] = {**reaction, "incident_tick": item["tick"]}
        result.update({
            "entries": entries, "planned": manifest.get("horizon"),
            "score": None, "audit": audit, "live_audit": live_audit,
            "state": steps[-1].get("after") if steps else initial,
        })


def observed_ids(entries):
    return {entry["key"] for entry in entries if entry["has_reply"]}


def join_events(events, replies, steps, key_name):
    key_type = int if key_name == "tick" else str

    def index(rows):
        return {row[key_name]: row for row in rows if type(row.get(key_name)) is key_type}

    requests = index(event for event in events if event.get("event") == "request_started")
    responses = index(replies)
    transitions = index(steps)
    keys = dict.fromkeys((*requests, *responses, *transitions))
    entries = []
    for key in keys:
        request, response, step = requests.get(key, {}), responses.get(key, {}), transitions.get(key)
        entries.append({
            "key": key, "requested_at": request.get("time"), "received_at": response.get("received_at"),
            "prompt": request.get("prompt"), "response": response.get("response", (step or {}).get("raw_response")),
            "has_reply": key in responses or step is not None, "step": step,
        })
    return entries


def handler(store, page):
    class MonitorHandler(BaseHTTPRequestHandler):
        def send_content(self, content, content_type, status=200):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; connect-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'")
            self.end_headers()
            self.wfile.write(content)

        def send_json(self, data, status=200):
            self.send_content(json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", status)

        def do_GET(self):
            path = urlsplit(self.path).path
            try:
                if path == "/":
                    self.send_content(page, "text/html; charset=utf-8")
                elif path == "/api/runs":
                    self.send_json(store.list_runs())
                elif path.startswith("/api/runs/"):
                    self.send_json(store.snapshot(path.removeprefix("/api/runs/")))
                else:
                    self.send_json({"error": "Not found"}, 404)
            except FileNotFoundError:
                self.send_json({"error": "Run not found"}, 404)
            except (OSError, ValueError, TypeError, KeyError):
                self.send_json({"error": "Run logs could not be read"}, 500)

        def log_message(self, *_args):
            pass

    return MonitorHandler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, default=DEFAULT_ROOT, help="Parent directory containing run logs")
    parser.add_argument("--port", type=int, default=8788)
    args = parser.parse_args()
    try:
        store = RunStore(args.run_dir)
        with ThreadingHTTPServer(("127.0.0.1", args.port), handler(store, PAGE.read_bytes())) as server:
            print(f"Run monitor: http://127.0.0.1:{server.server_port}/", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
