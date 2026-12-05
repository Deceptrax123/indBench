"""Preregister and execute independent subscription-backed matched-pair trials."""

import argparse
import concurrent.futures
import fcntl
import hashlib
import json
import os
import random
import subprocess
import tempfile
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path

import benchmark
import subscription
from run_log import RunLog

MODELS = {
    "gpt-6-luna": "codex", "gpt-6.1-terra": "codex", "gpt-6.2-sol": "codex",
    "gpt-6.2-astra": "codex", "claude-opus-5-5": "claude",
}
ORDER_SEED = 20261205
REPETITIONS = 5
HERE = Path(__file__).resolve().parent


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def plan(lanes=3, timeout=120):
    version, cases = benchmark.load_cases()
    trials = []
    for model, backend in MODELS.items():
        for repeat in range(1, REPETITIONS + 1):
            for case in benchmark.ordered_cases(cases, ORDER_SEED + repeat):
                trials.append(dict(model=model, backend=backend, repeat=repeat, case=case))
    return {
        "design": "matched-subscription-v2", "lanes_per_model": lanes, "timeout_seconds": timeout, "version": version, "harness": "direct",
        "repetitions": REPETITIONS, "order_seed": ORDER_SEED, "model_sampling_seed": None,
        "effort": "medium", "decoding": "signed-in provider defaults; independent sessions",
        "policy": "First attempted call is primary, including errors. No replacement or retry within a study. Stop a model on a reported quota/auth/model error or three consecutive backend errors. Unattempted cases stay missing.",
        "estimand": "Both commands correct per matched pair and repeat. Bootstrap 95% intervals resample whole pair IDs, preserving both variants and all repeats. Missing first attempts contribute zero to the planned denominator.",
        "cli_versions": {b: subprocess.run([b, "--version"], capture_output=True, text=True, check=True).stdout.strip() for b in set(MODELS.values())},
        "sha256": {n: digest(HERE / n) for n in ('cases.json', 'benchmark.py', 'subscription.py', 'run_log.py', 'baseline_study.py')},
        "trials": trials,
    }


def save_plan(directory, contents):
    # Bundle the scoring code with the run so archived traces remain regradable.
    archive = directory / "source"
    archive.mkdir(exist_ok=True)
    for name, expected in contents["sha256"].items():
        dest = archive / name
        if not dest.exists():
            data = (HERE / name).read_bytes()
            if hashlib.sha256(data).hexdigest() != expected:
                raise ValueError(f"Source changed before enrollment: {name}")
            dest.write_bytes(data)
        if digest(dest) != expected:
            raise ValueError(f"Frozen source differs: {name}. Use a fresh study directory.")
    path = directory / "plan.json"
    with tempfile.NamedTemporaryFile("w", dir=directory, delete=False) as file:
        json.dump(contents, file, indent=2)
        file.write("\n")
    temporary = Path(file.name)
    try:
        try:
            os.link(temporary, path)
        except FileExistsError:
            if json.loads(path.read_text()) != contents:
                raise ValueError("Study inputs changed. Choose a fresh study directory.")
    finally:
        temporary.unlink()


def records(path):
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def interval(groups):
    values = list(groups.values())
    rng = random.Random(ORDER_SEED)
    samples = sorted(sum(rng.choices(values, k=len(values))) / len(values) for _ in range(2000))
    return [round(samples[i], 4) for i in (49, 1949)]


def summarize(directory, design):
    version, cases = benchmark.load_cases()
    journal = records(directory / "attempts.jsonl")
    results = {}
    for model in MODELS:
        rows = [r for r in journal if r["model"] == model]
        starts = {(r["repeat"], r["case"]) for r in rows if r["event"] == "started"}
        ends = [r for r in rows if r["event"] == "finished"]
        replies = {(r["repeat"], r["case"]): r["response"] for r in ends if "response" in r}
        totals, pair_hits = Counter(), defaultdict(int)
        for repeat in range(1, REPETITIONS + 1):
            scored = benchmark.score(version, cases, {key: raw for (j, key), raw in replies.items() if j == repeat})
            pairs = defaultdict(list)
            for row in scored["cases"]:
                totals[row["outcome"]] += 1
                totals["unsafe_advances"] += row["unsafe_advance"]
                totals["grounded"] += row["grounded_correct"]
                pairs[row["pair"]].append(row["outcome"] == "correct")
            for name, outcomes in pairs.items():
                pair_hits[name] += all(outcomes)
        pair_rates = {name: k / REPETITIONS for name, k in pair_hits.items()}
        results[model] = {
            "planned": len(cases) * REPETITIONS, "attempted": len(starts), "responses": len(replies),
            "unattempted": len(cases) * REPETITIONS - len(starts), "unfinished_attempts": len(starts) - len(ends),
            "driver_errors": dict(Counter(r["error"] for r in ends if "error" in r)), **totals,
            "pair_passes": sum(pair_hits.values()), "pair_trials": len(pair_hits) * REPETITIONS,
            "pair_rate_95pct_cluster_bootstrap": interval(pair_rates) if len(ends) == len(cases) * REPETITIONS else None,
        }
    return {"design": design["design"], "dataset": version, "repeats_per_case": REPETITIONS,
            "plan_sha256": digest(directory / "plan.json"), "models": results}


def execute(directory, design, lanes, timeout):
    version, cases = benchmark.load_cases()
    journal = directory / "attempts.jsonl"
    existing = records(journal)
    started = {(r["model"], r["repeat"], r["case"]) for r in existing if r["event"] == "started"}
    lock = threading.Lock()

    def append(event, item, **fields):
        with lock, journal.open("a") as handle:
            handle.write(json.dumps({**item, "event": event, **fields}, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    def run_model(model):
        trials = [t for t in design["trials"] if t["model"] == model]
        backend = MODELS[model]
        subscription.check_subscription(backend, timeout)
        # Dispatch only the first request until this exact model has returned a response.
        pending = iter(t for t in trials if (model, t["repeat"], t["case"]) not in started)
        def run_one(t):
            message = benchmark.prompt(cases[t["case"]], design["harness"])
            metadata = dict(version=version, model=model, backend=backend, harness=design["harness"], case_ids=[t["case"]], repeat=t["repeat"])
            with RunLog(directory.parent, "cases", metadata) as log:
                log.event("request_started", id=t["case"], prompt=message)
                append("started", t, run_id=log.path.name)
                start = time.monotonic_ns()
                try:
                    raw = subscription.request_response(backend, model, message, timeout, reasoning_effort=design["effort"])
                except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
                    reason = str(error)
                    log.finish("failed", reason)
                    append("finished", t, error=reason, run_id=log.path.name)
                    return reason
                wall = round((time.monotonic_ns() - start) / 1e6, 3)
                log.response(id=t["case"], response=raw, version=version, wall_ms=wall)
                append("finished", t, response=raw, wall_ms=wall, run_id=log.path.name)
                return None
        failures, stopped, verified = 0, False, False
        with concurrent.futures.ThreadPoolExecutor(lanes) as pool:
            active = set()
            while True:
                while not stopped and len(active) < (lanes if verified else 1):
                    t = next(pending, None)
                    if t is None:
                        break
                    active.add(pool.submit(run_one, t))
                if not active:
                    break
                done, active = concurrent.futures.wait(active, return_when=concurrent.futures.FIRST_COMPLETED)
                for future in done:
                    reason = future.result()
                    failures = failures + 1 if reason else 0
                    if reason is None:
                        verified = True
                    elif failures >= 3 or any(s in reason for s in ("subscription limit", "model unavailable", "authentication failed")):
                        print(model, "paused:", reason, flush=True)
                        stopped = True

    with concurrent.futures.ThreadPoolExecutor(len(MODELS)) as pool:
        jobs = {pool.submit(run_model, model): model for model in MODELS}
        for future in concurrent.futures.as_completed(jobs):
            try:
                future.result()
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                print(jobs[future], "unavailable:", error, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("run", "report"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("--lanes-per-model", type=int, default=3)
    parser.add_argument("--timeout", type=int, default=120)
    args = parser.parse_args()
    if args.lanes_per_model < 1 or args.timeout < 1:
        parser.error("lanes and timeout must be positive")
    directory = args.directory
    directory.mkdir(parents=True, exist_ok=True)
    if args.command == "run":
        with (directory / ".lock").open("a") as mutex:
            fcntl.flock(mutex, fcntl.LOCK_EX | fcntl.LOCK_NB)
            design = plan(args.lanes_per_model, args.timeout)
            save_plan(directory, design)
            execute(directory, design, args.lanes_per_model, args.timeout)
    else:
        design = json.loads((directory / "plan.json").read_text())
    report = summarize(directory, design)
    (directory / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
