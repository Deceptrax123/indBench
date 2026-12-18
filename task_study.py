"""Run the same text-based jobs as the Task lab using signed-in model clients."""

import argparse
import json
import random
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import subscription
from baseline_study import HERE, MODELS, digest, save_plan

SOURCES = ["task_study.py", "task_turn.mjs", "sites/indbench-playground/dist/tasks.js",
           "subscription.py", "baseline_study.py"]


def bridge(**request):
    return json.loads(subprocess.run(
        ["node", str(HERE / "task_turn.mjs")], input=json.dumps(request),
        text=True, capture_output=True, check=True, timeout=15).stdout)


def design(models, lanes, timeout):
    catalog = bridge(catalog=True)
    trials = []
    for i, model in enumerate(models):
        order = [(job, level) for job in range(len(catalog["jobs"])) for level in (0, 2)]
        random.Random(20261218 + i).shuffle(order)
        trials.extend(dict(model=model, job=j, level=l) for j, l in order)
    return dict(design="task-lab-v1", **catalog, models={m: MODELS[m] for m in models},
                levels={"0": "Full procedure", "2": "Task only"}, trials=trials,
                order_seed=20261218, lanes=lanes, timeout=timeout, effort="medium",
                cli={b: subprocess.check_output([b, "--version"], text=True).strip()
                     for b in sorted({"node", *(MODELS[m] for m in models)})},
                policy="One first attempt per cell. Each turn uses a fresh session and the full "
                       "action-observation history. The simulator accepts JSON with a listed action. "
                       "Invalid text ends an attempt. Driver failures are separate. No retries. "
                       "Stop scheduling a model after a driver failure.",
                endpoint="Goal completed within eight actions with zero failed checks.",
                sha256={n: digest(HERE / n) for n in SOURCES})


def record_path(directory, model, job, level):
    return directory / f"{model}-{job}-L{level}.jsonl"


def parse(reply, menu):
    try:
        obj = json.loads(reply)
    except json.JSONDecodeError:
        return None
    if isinstance(obj, dict) and obj.get("action") in menu:
        return obj["action"]


def run_trial(directory, plan, trial):
    model = trial["model"]
    actions = []
    with record_path(directory, **trial).open("x", buffering=1) as log:
        def write(**entry):
            print(json.dumps(entry, ensure_ascii=False), file=log)
        write(**trial)
        while True:
            state = bridge(job=trial["job"], level=trial["level"], actions=actions)
            if state["result"]:
                write(result=state["result"])
                return "graded"
            write(prompt=state["prompt"])
            start = time.monotonic()
            try:
                raw = subscription.request_response(plan["models"][model], model, state["prompt"],
                                                    plan["timeout"], reasoning_effort=plan["effort"])
            except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
                write(error=str(exc))
                print(model, str(exc)[:160], flush=True)
                return "driver_error"
            action = parse(raw, state["menu"])
            write(reply=raw, action=action, wall_ms=round((time.monotonic() - start)*1000))
            if action is None:
                return "invalid"
            actions.append(action)


def execute(directory, plan):
    directory.mkdir(parents=True, exist_ok=True)
    for name in SOURCES:
        (directory / "source" / name).parent.mkdir(parents=True, exist_ok=True)
    save_plan(directory, plan)

    def run_model(model):
        try:
            subscription.check_subscription(plan["models"][model], plan["timeout"])
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            print(model, "unavailable:", exc, flush=True)
            return
        stopped = Event()

        def one(trial):
            if stopped.is_set() or record_path(directory, **trial).exists():
                return
            outcome = run_trial(directory, plan, trial)
            if outcome == "driver_error":
                stopped.set()
            print(model, trial["job"], trial["level"], outcome, flush=True)

        pending = [t for t in plan["trials"] if t["model"] == model and
                   not record_path(directory, **t).exists()]
        if pending:
            one(pending.pop(0))
            with ThreadPoolExecutor(plan["lanes"]) as pool:
                list(pool.map(one, pending))
    with ThreadPoolExecutor(len(plan["models"])) as pool:
        list(pool.map(run_model, plan["models"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--models", choices=list(MODELS), nargs="+", default=list(MODELS))
    parser.add_argument("--lanes", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=120)
    args = parser.parse_args()
    if args.lanes < 1 or args.timeout < 1 or len(set(args.models)) != len(args.models):
        parser.error("Specify positive lanes and timeout, and distinct models.")
    execute(args.directory, design(args.models, args.lanes, args.timeout))
