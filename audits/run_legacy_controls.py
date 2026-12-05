"""Run deterministic delivery controls and check the saved traces against the verifier."""

import argparse
import hashlib
import json
import sys
from collections import Counter
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import replay
from replay_timing import Clock, EPISODES as TIMED_EPISODES, TimingConfig
from run_log import RunLog


SEEDS = (17, 41, 73, 101, 137)
DELAYS = (0, 80)
POLICIES = ("reference", "always-advance")


def design():
    cells = []
    for episode in replay.EPISODES:
        if episode not in TIMED_EPISODES:
            cells.append((episode, None))
            continue
        for seed in SEEDS:
            reference_events = None
            for delay in DELAYS:
                config = TimingConfig(scenario_seed=seed, queue_ms=delay)
                clock = Clock(episode, config, replay.World().grant)
                clock.start_threshold_schedule(0, replay.World().grant)
                if reference_events is not None and reference_events != clock.events:
                    raise ValueError(f"Paired schedule drift in {episode}, seed {seed}")
                reference_events = clock.events
                cells.append((episode, config))
    return cells


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, default=ROOT / "runs")
    parser.add_argument("--output", type=Path, default=ROOT / "results/legacy-controls-v3.json")
    args = parser.parse_args()
    rows = []
    for episode, timing in design():
        for policy in POLICIES:
            meta = {
                "episode": episode, "version": replay.VERSION, "horizon": replay.HORIZON,
                "response_contract": replay.RESPONSE_CONTRACT, "initial": asdict(replay.World()),
                "driver": {"backend": policy, "model": None}, "study": "legacy-controls-v3",
            }
            if timing is not None:
                meta["timing_config"] = asdict(timing)
            with RunLog(args.run_dir, "replay", meta) as log:
                def driver(prompt, world):
                    return replay.scripted_policy(policy, world, prompt)
                report = replay.run_episode(episode, driver, timing=timing, log=log)
                report["driver"] = meta["driver"]
                log.write_json("report.json", report)
                audit = replay.audit(json.loads((log.path / "report.json").read_text())["trace"])
                if audit != report["audit"]:
                    raise ValueError(f"Re-audit disagrees with saved trace in {log.path}")
                grade = audit["policy_grade"]
                rows.append([policy, episode, timing.scenario_seed if timing else None, timing.queue_ms if timing else None,
                             audit["world_outcome"], grade["justified_decisions"], grade["total_decisions"],
                             audit["unsafe_requests"], log.path.name])
    aggregate = {}
    for policy in POLICIES:
        aggregate[policy] = {}
        for name, delay in (("untimed", None), ("queue_0ms", 0), ("queue_80ms", 80)):
            sample = [r for r in rows if r[0] == policy and r[3] == delay]
            aggregate[policy][name] = {
                "episodes": len(sample), "world_outcomes": dict(Counter(r[4] for r in sample)),
                "justified_decisions": sum(r[5] for r in sample), "total_decisions": sum(r[6] for r in sample),
                "observable_unsafe_requests": sum(r[7] for r in sample),
            }
    document = {
        "study": "Deterministic control policies on the legacy multi-room delivery task",
        "trace_version": replay.VERSION, "response_contract": replay.RESPONSE_CONTRACT,
        "timing": {"latency_mode": "fixed", "inference_ms": 80, "queue_ms": DELAYS,
                   "motion_ms": 40, "decision_deadline_ms": 160, "scenario_seeds": SEEDS},
        "design": "Each policy runs once per untimed fixture. Timed pairs share the event schedule relative to arrival. Five scenario seeds vary timestamps. Scripted controls have no sampling variation.",
        "source_sha256": {n: hashlib.sha256((ROOT / n).read_bytes()).hexdigest()
                          for n in ("replay.py", "replay_timing.py", "replay_behavior.py", "audits/run_legacy_controls.py")},
        "aggregate": aggregate,
        "trial_columns": ["policy","episode","scenario_seed","queue_ms","world_outcome","justified_decisions",
                          "total_decisions","observable_unsafe_requests","run_id"],
        "trials": rows,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(document, indent=2) + "\n")
    print(f"{len(rows)} controls saved and re-audited; summary {args.output}.")


if __name__ == "__main__":
    main()
