"""Optional, post-hoc Task lab continuation. Never change an original attempt."""

import argparse
import json
import subprocess
from pathlib import Path

from task_study import HERE, bridge, digest, parse, record_path, subscription


def decode(text, menu):
    # Never guess between objects, extract prose commands, or fix malformed JSON.
    if text.count("{") != 1 or text.count("}") != 1:
        return None
    return parse(text[text.index("{"):text.index("}") + 1], menu)


def diagnostic(directory, trial, plan, *, collect=False):
    """Re-use the first rejected reply, then get only previously unasked turns."""
    source = record_path(directory, **trial)
    path = directory / "diagnostic" / source.name
    if not source.is_file() or (not collect and not path.exists()):
        return None
    events = [json.loads(line) for line in source.read_text().splitlines()]
    if not events or "reply" not in events[-1] or events[-1]["action"] is not None:
        return None
    actions = [e["action"] for e in events[:-1] if "action" in e]
    state = lambda: bridge(job=trial["job"], level=trial["level"], actions=actions)
    view = state()
    action = decode(events[-1]["reply"], view["menu"])
    if action is None:
        return None
    meta = dict(source_sha256=digest(source), decoder_sha256=digest(Path(__file__)), recovered=action)
    if collect:
        if path.exists():
            return None
        path.parent.mkdir(exist_ok=True)
        with path.open("x") as log:
            print(json.dumps(meta), file=log)
    else:
        recorded = iter(json.loads(line) for line in path.read_text().splitlines())
        if next(recorded) != meta:
            raise ValueError(f"Continuation inputs changed: {path}")
    actions.append(action)
    while True:
        view = state()
        if view["result"]:
            result = view["result"]
            break
        if collect:
            model = trial["model"]
            try:
                raw = subscription.request_response(plan["models"][model], model, view["prompt"],
                                                    plan["timeout"], reasoning_effort=plan["effort"])
                entry = dict(prompt=view["prompt"], reply=raw)
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
                entry = dict(prompt=view["prompt"], error=str(exc))
            with path.open("a") as log:
                print(json.dumps(entry, ensure_ascii=False), file=log)
        else:
            entry = next(recorded)
            if entry["prompt"] != view["prompt"]:
                raise ValueError(f"Continuation prompt mismatch: {path}")
        reply = entry.get("reply", "")
        action = parse(reply, view["menu"]) or decode(reply, view["menu"])
        if action is None:
            result = dict(history=view["history"], outcome="Client error" if "error" in entry else "Invalid reply")
            break
        actions.append(action)
    if not collect and next(recorded, None) is not None:
        raise ValueError(f"Data after diagnostic ended: {path}")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    plan = json.loads((args.directory / "plan.json").read_text())
    for name, expected in plan["sha256"].items():
        if digest(HERE / name) != expected:
            raise ValueError("Study source changed")
    for model, backend in plan["models"].items():
        trials = [t for t in plan["trials"] if t["model"] == model]
        # Submit follow-up requests only after the entire model arm has ended.
        if not all(record_path(args.directory, **t).is_file() for t in trials):
            continue
        subscription.check_subscription(backend, plan["timeout"])
        for t in trials:
            r = diagnostic(args.directory, t, plan, collect=True)
            if r:
                print(t, r["outcome"], flush=True)
                if r["outcome"] == "Client error":
                    break
