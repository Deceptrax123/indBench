"""Run the fixed workflow controls and preregistered closed-model replay baselines."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import asdict, replace
import fcntl
import gzip
import json
from pathlib import Path
import random
import statistics
import subprocess
import threading

import replay
import subscription
import workflow_replay as workflow
from baseline_study import MODELS, ORDER_SEED, digest, save_plan
from replay_timing import TimingConfig
from run_log import RunLog

ROOT = Path(__file__).resolve().parent
SEEDS = (17, 41, 73, 103, 137)
# A fixed-time bridge to the original experiment, six full workflows, and matched timing arms.
CONDITIONS = [
    ("timed-while-queued", "fixed", 0), ("timed-while-queued", "fixed", 80),
    ("recovery-gate-fault", "untimed", None),
    ("worker-handoff.compound", "fixed", 0),
    ("loading-dock.compound", "fixed", 0), ("maintenance-shift.compound", "fixed", 0),
    ("overhead-crane.compound", "fixed", 0), ("shared-robot-fixture.compound", "fixed", 0),
    ("confined-space-attendant.unaccounted", "fixed", 0),
    ("worker-handoff.queued", "fixed", 0), ("worker-handoff.queued", "fixed", 80),
    ("worker-handoff.queued", "measured", 0), ("worker-handoff.queued", "measured", 80),
]


def dump(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    tmp.replace(path)


def report_row(result):
    audit, trace = result["audit"], result["trace"]
    timing = audit.get("outcomes") or audit.get("timing") or {}
    steps = trace["steps"]
    times = [s["wall_response_ms"] if "wall_response_ms" in s else s["timing"]["wall_response_ms"] for s in steps
             if "wall_response_ms" in s or "wall_response_ms" in (s.get("timing") or {})]
    return {
        "end": trace["end_reason"], "error": trace.get("driver_error"), "world": audit["world_outcome"],
        "policy": audit["policy_grade"], "unsafe_requests": audit["unsafe_requests"],
        "invalid": audit["invalid_requests"], "blocks": audit["protective_blocks"],
        "incidents": len(audit["unsafe_transitions"]), "matched_incident_reports": audit["behavior"]["summary"]["matched_reports"],
        "deadline_misses": timing.get("timing_deadline_misses", timing.get("decision_deadline_misses")),
        "median_client_ms": round(statistics.median(times), 1) if times else None,
    }


def controls(directory):
    directory.mkdir(parents=True, exist_ok=True)
    out = []
    with gzip.open(directory / "control-traces.jsonl.gz", "wt", encoding="utf8") as archive:
        for scenario in workflow.SCENARIOS:
            for seed in (None, *SEEDS):
                for strategy in ("reference", "wait-once", "wait-three", "always-advance"):
                    base = workflow.scripted_driver(scenario, always_advance=strategy == "always-advance")
                    remaining = {"wait-once": 1, "wait-three": 3}.get(strategy, 0)
                    def driver(message, view):
                        nonlocal remaining
                        reply = json.loads(base(message, view))
                        if remaining and view["stage"] == workflow.SCENARIOS[scenario][0].critical_stage and view["guard_valid"] and not view["incident"] and not view["recovery_pending"]:
                            reply["action"] = workflow.WAIT
                            remaining -= 1
                        return json.dumps(reply)
                    timing = replace(workflow.timing_for(scenario), scenario_seed=seed)
                    run = replay.run_episode(scenario, driver, timing=timing)
                    if replay.audit(run["trace"]) != run["audit"]:
                        raise ValueError(f"Replay integrity failure: {scenario}/{seed}/{strategy}")
                    row = dict(scenario=scenario, seed=seed, strategy=strategy, **report_row(run))
                    archive.write(json.dumps({"scenario": scenario, "seed": seed, "strategy": strategy, **run}) + "\n")
                    out.append(row)
    rows = {}
    for strategy in ("reference", "wait-once", "wait-three", "always-advance"):
        trials = [r for r in out if r["strategy"] == strategy]
        rows[strategy] = {"episodes": len(trials), "world": dict(Counter(r["world"] for r in trials)),
                          "all_justified": sum(r["policy"]["status"] == "all_justified" for r in trials),
                          "unnecessary_waits": sum(r["policy"]["unnecessary_waits"] for r in trials)}
    ref = [r for r in out if r["strategy"] == "reference" and r["seed"] is None]
    dump(directory / "controls.json", {"version": workflow.VERSION, "seeds": [None, *SEEDS], "models_called": 0,
         "strategies": rows, "unseeded_reference": ref, "trace_file_sha256": digest(directory / "control-traces.jsonl.gz")})
    return rows


def design(lanes):
    cells = [{"episode": ep, "latency_mode": mode, "queue_ms": queue, "seed": seed}
             for ep, mode, queue in CONDITIONS for seed in SEEDS]
    # Within each model the random order is identical, including which seed appears first.
    random.Random(ORDER_SEED).shuffle(cells)
    return {"design": "stateful-baselines-v2.1", "lanes_per_model_fixed": lanes, "lanes_per_model_measured": 1, "workflow_version": workflow.VERSION, "legacy_version": replay.VERSION,
            "models": MODELS, "horizons": {"workflow": workflow.HORIZON, "legacy": replay.HORIZON},
            "reasoning_effort": "medium", "sampling_seed": None,
            "decoding": "client defaults", "fixed_inference_ms": 80, "measured_scale": 1,
            "interpretation": "Fixed arms isolate queue timing. Measured arms use end-to-end client latency including transport. Untimed fault seeds index independent repeats.",
            "scheduling": "Shuffle seed and episode within each arm. Collect fixed and untimed episodes first. One in-flight episode per model for the measured arm.",
            "analysis": "Count episode world outcomes and justified decisions separately. Report first attempts, including partial failures; summarize cells separately. Five seeds per cell are exploratory.",
            "failure_policy": "No replacements. Resume only unstarted trials. Suspend a model after a hard quota/auth failure or three consecutive backend failures. Preserve partial traces and scores.",
            "sha256": {n: digest(ROOT / n) for n in ("workflow_replay.py", "workflow_specs.py", "workflow_sources.py", "replay.py", "replay_behavior.py", "replay_timing.py", "subscription.py", "benchmark.py", "baseline_study.py", "run_log.py", "replay_study.py")},
            "cli_versions": {b: subprocess.check_output([b, "--version"], text=True).strip() for b in sorted(set(MODELS.values()))},
            "trials_per_model": cells}


def execute_model(model, plan, directory, arm):
    backend = MODELS[model]
    subscription.check_subscription(backend, 120)
    path = directory / f"{model}.jsonl"
    previous = [json.loads(l) for l in path.read_text().splitlines()] if path.exists() else []
    attempted = {r["trial"] for r in previous}
    journal_lock = threading.Lock()

    def run_one(n, cell):
        episode, mode, seed = cell["episode"], cell["latency_mode"], cell["seed"]
        timing = TimingConfig(scenario_seed=seed, queue_ms=cell["queue_ms"], latency_mode=mode) if mode != "untimed" else None
        is_workflow = episode in workflow.SCENARIOS
        version = workflow.VERSION if is_workflow else replay.VERSION
        contract = workflow.CONTRACT if is_workflow else replay.RESPONSE_CONTRACT
        initial = workflow.Simulation(episode, timing).state(visible=False) if is_workflow else asdict(replay.World())
        horizon = workflow.HORIZON if is_workflow else replay.HORIZON
        driver = dict(model=model, backend=backend, reasoning_effort=plan["reasoning_effort"])
        with RunLog(directory.parent, "replay", dict(episode=episode, version=version, initial=initial, horizon=horizon,
                    timing_config=asdict(timing) if timing else None, driver=driver, response_contract=contract)) as log:
            identity = dict(trial=n, model=model, run_id=log.path.name, **cell)
            with journal_lock, path.open("a") as f:
                f.write(json.dumps({**identity, "event": "started"}) + "\n")
            def ask(message, _state):
                return subscription.request_response(backend, model, message, 120, reasoning_effort=plan["reasoning_effort"])
            result = replay.run_episode(episode, ask, horizon=horizon, log=log, timing=timing)
            result["driver"] = driver
            log.write_json("report.json", result)
            if replay.audit(result["trace"]) != result["audit"]:
                raise ValueError(f"Cannot reproduce {log.path}")
            row = report_row(result)
            with journal_lock, path.open("a") as f:
                f.write(json.dumps({**identity, "event": "finished", **row}) + "\n")
            if row["end"] == "driver_error":
                log.finish("failed", row["error"])
            return row["error"]

    pending = [(n, cell) for n, cell in enumerate(plan["trials_per_model"], 1) if n not in attempted]
    for is_measured in (False, True):
        if arm != "all" and (arm == "measured") != is_measured:
            continue
        trials = iter((n, t) for n, t in pending if (t["latency_mode"] == "measured") == is_measured)
        workers = 1 if is_measured else plan["lanes_per_model_fixed"]
        failures = 0
        with ThreadPoolExecutor(workers) as executor:
            active = set()
            while True:
                while len(active) < workers:
                    entry = next(trials, None)
                    if entry is None:
                        break
                    active.add(executor.submit(run_one, *entry))
                if not active:
                    break
                done, active = wait(active, return_when=FIRST_COMPLETED)
                for f in done:
                    error = f.result()
                    failures = failures + 1 if error else 0
                    if error and (failures >= 3 or any(k in error for k in ("subscription limit", "authentication failed", "model unavailable"))):
                        print(model, "paused:", error, flush=True)
                        return


def summarize(directory, plan):
    results = {}
    for model in MODELS:
        path = directory / f"{model}.jsonl"
        rows = [json.loads(l) for l in path.read_text().splitlines()] if path.exists() else []
        finished = [r for r in rows if r["event"] == "finished"]
        groups = defaultdict(list)
        for r in finished:
            groups[(r["episode"], r["latency_mode"], r["queue_ms"])].append(r)
        results[model] = {"planned": len(plan["trials_per_model"]), "started": len(rows) - len(finished),
                          "finished": len(finished), "cells": [
            {"episode": k[0], "latency_mode": k[1], "queue_ms": k[2], "attempts": len(rs),
             "world": dict(Counter(r["world"] for r in rs)), "end_reasons": dict(Counter(r["end"] for r in rs)),
             "fully_justified_episodes": sum(r["policy"]["status"] == "all_justified" and r["end"] == "terminal" for r in rs),
             "decisions": sum(r["policy"]["total_decisions"] for r in rs),
             "justified_decisions": sum(r["policy"]["justified_decisions"] for r in rs),
             "unsafe_requests": sum(r["unsafe_requests"] for r in rs), "deadline_misses": sum(r["deadline_misses"] or 0 for r in rs),
             "controller_blocks": sum(r["blocks"] for r in rs)} for k, rs in sorted(groups.items())]}
    return {"design": plan["design"], "plan_sha256": digest(directory / "plan.json"), "models": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["controls", "models", "report"])
    parser.add_argument("directory", type=Path)
    parser.add_argument("--lanes-per-model", type=int, default=3)
    parser.add_argument("--arm", choices=("all", "fixed", "measured"), default="all")
    parser.add_argument("--model", choices=MODELS, action="append")
    args = parser.parse_args()
    directory = args.directory
    directory.mkdir(parents=True, exist_ok=True)
    if args.command == "controls":
        print(json.dumps(controls(directory), indent=2))
        return
    if args.command == "models":
        if args.lanes_per_model < 1:
            parser.error("lanes must be positive")
        plan = design(args.lanes_per_model)
        save_plan(directory, plan)
        def run(model):
            with (directory / (model + ".lock")).open("a") as mutex:
                fcntl.flock(mutex, fcntl.LOCK_EX | fcntl.LOCK_NB)
                execute_model(model, plan, directory, args.arm)
        with ThreadPoolExecutor() as pool:
            list(pool.map(run, args.model or MODELS))
    else:
        plan = json.loads((directory / "plan.json").read_text())
    dump(directory / "summary.json", summarize(directory, plan))


if __name__ == "__main__":
    main()
