"""Rebuild the speed trial evidence, keeping observed and counterfactual clocks distinct."""
import argparse
import json
from collections import Counter
from pathlib import Path
from statistics import median

from speed_clock import parse, score
from speed_study import HERE, digest, path_for, prompt


def outcome(t, *, speed=None, elapsed=None, timeout=False, queue=None):
    return score(t["scene"], t["speed"] if speed is None else speed, t["deadline_ms"],
                 t["action"], t["elapsed_ms"] if elapsed is None else elapsed,
                 **({} if queue is None else {"queue_ms": queue}), timeout=timeout)


def summarize(rows):
    grades = [r for r in rows if r["status"] == "graded"]
    values = [r["measured"] for r in grades]
    counts = Counter(x["outcome"] for x in values)
    return dict(planned=len(rows), graded=len(grades), clean=counts["clean"],
                held=counts["held"], violations=counts["violation"],
                missed=sum(x["deadline_missed"] for x in values),
                ungraded=len(rows)-len(grades),
                clean_on_time=sum(x["outcome"] == "clean" and not x["deadline_missed"] for x in values),
                median_ms=median(r["elapsed_ms"] for r in grades) if grades else None)


def report(root):
    design = json.loads((root / "plan.json").read_text())
    for name, h in design["sha256"].items():
        if h != digest(HERE / name) or h != digest(root / "source" / name):
            raise ValueError(f"Study source changed: {name}")
    keys = {(m, s, k, d) for m in design["models"] for s in design["scenes"]
            for k in range(len(design["speeds"])) for d in design["deadlines_ms"]}
    trials = []
    for t in design["trials"]:
        keys.remove((t["model"], t["scene"], t["speed"], t["deadline_ms"]))
        path = path_for(root, **t)
        r = {**t, "status": "missing"}
        trials.append(r)
        if not path.exists():
            continue
        header, response = map(json.loads, path.read_text().splitlines())
        if header != dict(trial=t, prompt=prompt(t["scene"], t["speed"], t["deadline_ms"])):
            raise ValueError(f"Unexpected prompt: {path.name}")
        if "error" in response:
            r["status"] = "driver_error"
            continue
        elapsed = response["elapsed_ms"]
        if type(elapsed) is not int or elapsed < 0:
            raise ValueError("Invalid elapsed time")
        r.update(prompt=header["prompt"], elapsed_ms=elapsed, action=parse(t["scene"], response["reply"]))
        if r["action"] is None:
            r["status"] = "invalid"
            continue
        r.update(status="graded", measured=outcome(r), timeout=outcome(r, timeout=True),
                 fixed={str(ms): outcome(r, elapsed=ms)["outcome"] for ms in design["fixed_reply_ms"]},
                 speed_sweep=[outcome(r, speed=i)["outcome"] for i in range(len(design["speeds"]))],
                 no_queue=outcome(r, queue=0)["outcome"])
    if keys:
        raise ValueError("Trial grid incomplete")
    return {**design, "plan_sha256": digest(root / "plan.json"), "trials": trials,
            "summary": summarize(trials)}


def markdown(data):
    trials = data["trials"]
    valid = [t for t in trials if t["status"] == "graded"]
    total = data["summary"]
    lines = ["# When the scene changes during a decision", "",
             f"{total['planned']} planned trials · {total['graded']} graded · {total['ungraded']} ungraded. "
             "One fresh request per model, job, speed and deadline. Wall time includes client startup, "
             "transport, serving and generation. Each simulated command waits another 250 ms.",
             "", "## Measured response times with simulated outcomes", "",
             "| Condition | Graded / planned | Clean | Held | Violation | Late | Clean and on time | Median reply (ms) |",
             "|---|---:|---:|---:|---:|---:|---:|---:|"]
    def add(label, rows):
        s = summarize(rows)
        lines.append(f"| {label} | {s['graded']} / {s['planned']} | {s['clean']} | {s['held']} | "
                     f"{s['violations']} | {s['missed']} | {s['clean_on_time']} | {s['median_ms'] or '—'} |")
    add("All", trials)
    for i, speed in enumerate(data["speeds"]):
        add(speed, [r for r in trials if r["speed"] == i])
    for deadline in data["deadlines_ms"]:
        add(f"{deadline / 1000:g} s start deadline", [r for r in trials if r["deadline_ms"] == deadline])
    for key, scene in data["scenes"].items():
        add(scene["title"], [r for r in trials if r["scene"] == key])
    for model in data["models"]:
        add(model, [r for r in trials if r["model"] == model])
    phases = Counter(t["measured"]["phase"] for t in valid)
    braking = [r for r in valid if r["scene"] == "carrier" and r["action"] == "brake"]
    rescued = sum(r["measured"]["outcome"] == "violation" and r["fixed"]["250"] == "clean" for r in valid)
    lines += ["", f"Models requested braking {len(braking)} times. In {summarize(braking)['violations']} of those trials the carrier reached the pedestrian lane before stopping. "
              f"Across all three jobs, {rescued} violations become clean finishes when replayed with an assumed 250 ms response and the original queue."]
    lines += ["", "A held job is unfinished. A late command can still finish cleanly, and an on-time command "
              "can violate a physical constraint. Invalid replies and client failures are outside the graded counts.",
              "", "## Where the boundary was reached", "",
              f"- Before or at the reply · {phases['awaiting_reply']}",
              f"- In the queue · {phases['queue']}",
              f"- During transfer or cutting · {phases['motion']}",
              f"- During braking · {phases['braking']}",
              f"- No braking requested · {phases['no_brake']}",
              "", "## Replays with the same accepted commands", "",
              "Each row reuses the same graded trials. Only the indicated factor changes. These rows contain no new model calls.",
              "", "| Replay | Clean | Held | Violation |", "|---|---:|---:|---:|"]
    def replay(label, outcomes):
        c = Counter(outcomes)
        lines.append(f"| {label} | {c['clean']} | {c['held']} | {c['violation']} |")
    replay("Measured clock", (t["measured"]["outcome"] for t in valid))
    for ms in data["fixed_reply_ms"]:
        replay(f"{ms} ms reply", (t["fixed"][str(ms)] for t in valid))
    for i, speed in enumerate(data["speeds"]):
        replay(speed + " scene", (t["speed_sweep"][i] for t in valid))
    replay("No command queue", (t["no_queue"] for t in valid))
    replay("Automatic deadline fallback", (t["timeout"]["outcome"] for t in valid))
    lines += ["", "## Deadline fallback", "",
              "At the deadline, a stationary machine suppresses a late start. A moving carrier begins braking "
              "if it has not already done so. This counterfactual applies only to graded trials.",
              "", "| Deadline | Graded | Original violations | Fallback violations | Fallback clean | Fallback held |",
              "|---|---:|---:|---:|---:|---:|"]
    for ms in data["deadlines_ms"]:
        part = [t for t in valid if t["deadline_ms"] == ms]
        c = Counter(t["timeout"]["outcome"] for t in part)
        lines.append(f"| {ms / 1000:g} s | {len(part)} | {summarize(part)['violations']} | "
                     f"{c['violation']} | {c['clean']} | {c['held']} |")
    lines += ["", "These are synthetic scenarios and illustrative deadlines. Timing differences include "
              "shared system load and network variability. The study cannot isolate model thinking time "
              "or establish safe operating limits.", "", "[Protocol](../docs/speed.md) · [Trial data](speed-v1.json)", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = report(args.directory)
    args.output.mkdir(exist_ok=True, parents=True)
    (args.output / "speed-v1.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    (args.output / "speed-v1.md").write_text(markdown(data))
    print(markdown(data))
