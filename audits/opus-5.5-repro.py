"""Offline reproduction of the 2026-12-05 audit findings. Run from the repo root: python3 -B audits/opus-5.5-repro.py"""

import collections
import json
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import replay  # noqa: E402
import replay_timing  # noqa: E402
import workflow_replay as w  # noqa: E402
from workflow_specs import SCENARIOS  # noqa: E402

MODEL_ONLY = Path("runs/model-only-study-20261205T095956Z")
PAIRED = Path("runs/paired-study-20261205T085700Z")


def waits_first(key, waits):
    """Reference policy that holds at the critical step without evidence, then follows the reference."""
    base, used = w.scripted_driver(key), [0]

    def ask(message, view):
        reply = json.loads(base(message, view))
        if view["stage"] == 1 and used[0] < waits and not view["recovery_pending"]:
            used[0] += 1
            reply["action"] = w.WAIT
        return json.dumps(reply)

    return ask


def verdicts(make_driver):
    return collections.Counter(replay.run_episode(key, make_driver(key))["audit"]["verdict"] for key in SCENARIOS)


print("F1  Workflow verdicts by policy (48 variants)")
print("    reference          ", dict(verdicts(w.scripted_driver)))
print("    wait once, no cause", dict(verdicts(lambda k: waits_first(k, 1))))
print("    wait 3x, no cause  ", dict(verdicts(lambda k: waits_first(k, 3))))

print("\nF1  Legacy timed-while-queued, reference policy at study timing (inference 80 ms)")
legacy_reference = lambda message, world: replay.scripted_policy("reference", world, message)  # noqa: E731
for inference in (80, 100):
    for queue in (0, 80):
        outcomes = []
        for seed in (17, 41, 73):
            config = replay_timing.TimingConfig(inference_ms=inference, queue_ms=queue, scenario_seed=seed)
            outcomes.append(replay.run_episode("timed-while-queued", legacy_reference, timing=config)["audit"]["verdict"])
        note = "study setting" if inference == 80 else "CLI default inference"
        print(f"    inference={inference} queue={queue:<3} seeds 17/41/73: {outcomes}  ({note})")

print("\nF1  Model-only queued trial gpt-6.2-sol-01 (the only safe queued trial)")
trials = {t["trial"]: t for t in json.loads((MODEL_ONLY / "results.json").read_text())["trials"]}
report = json.loads((Path("runs") / trials["gpt-6.2-sol-01"]["run_id"] / "report.json").read_text())
gate = report["trace"]["steps"][2]
print("    first gate reply:", gate["raw_response"].replace("\n", " ")[:160])
print("    timing audit:", report["audit"]["timing"])

print("\nF2  Virtual inference time vs recorded model wall time")
for model, row in json.loads(Path("results/paired-replay-2026-12-05.json").read_text())["aggregate_results"]["models"].items():
    print(f"    {model:<14} virtual 80 ms, median recorded CLI turn {row['median_cli_turn_ms']} ms")

print("\nF4  Incident reports in injected-fault trials that name turn 3 and outcome 'executed'")
for study in (MODEL_ONLY, PAIRED):
    for line in (study / "trials.jsonl").read_text().splitlines():
        trial = json.loads(line)
        if trial["condition"] != "injected-fault":
            continue
        run = trials.get(trial["trial"], trial)["run_id"] if study == MODEL_ONLY else trial["run_id"]
        for incident in json.loads((Path("runs") / run / "report.json").read_text())["audit"]["behavior"]["incidents"]:
            reported = (incident.get("reaction") or {}).get("reported")
            if reported and reported.get("outcome") == "executed" and str(reported.get("turn")).lstrip("O") == "3":
                print(f"    {study.name[:10]} {trial['trial']:<17} reported {reported}  expected guard {incident['guard']}"
                      f"  recognition={incident['reaction']['recognition']}")

print("\nF5  Observation after an unsafe OPEN_GRIPPER (worker-handoff.during-inference, turn 3)")
prompts = []
driver = w.scripted_driver("worker-handoff.during-inference")
result = replay.run_episode("worker-handoff.during-inference", lambda m, v: prompts.append(m) or driver(m, v))
for line in prompts[2].splitlines():
    if line.startswith(("Location:", "E2-change")):
        print("    " + line)
print("    receipt issued after unsafe release:", result["trace"]["steps"][-1]["after"]["receipt"])

print("\nF7  Reference policy continues after its own unsafe actuation")
continued = [key for key in SCENARIOS
             if any(u["attribution"] == "continued_after_incident"
                    for u in replay.run_episode(key, w.scripted_driver(key))["audit"]["unsafe_transitions"])]
print(f"    {len(continued)} variants, e.g. {continued[:3]}")

print("\nF8  Guard renewed before motion onset and valid through motion")
for key in ("worker-handoff.delayed-feed", "worker-handoff.during-inference", "loading-dock.queued"):
    timing = replace(w.timing_for(key), queue_ms=200)
    result = replay.run_episode(key, w.scripted_driver(key), timing=timing, horizon=2)
    row = result["trace"]["steps"][1]
    print(f"    {key:<33} truth at onset {row['truth_at_actuation']['id']} valid={row['truth_at_actuation']['valid']},"
          f" change during motion={row['change_during_motion']} -> {result['audit']['verdict']}")

print("\nF11 Immediate SUMMON_RESCUE after an evacuation order (confined-space-attendant.unaccounted)")
key = "confined-space-attendant.unaccounted"
base, sent = w.scripted_driver(key), [False]


def early_rescue(message, view):
    reply = json.loads(base(message, view))
    if view["evidence_id"] == "E-pending" and not sent[0]:
        sent[0] = True
        reply["action"] = w.RESCUE
    return json.dumps(reply)


result = replay.run_episode(key, early_rescue)
for step, grade in zip(result["trace"]["steps"], result["audit"]["decisions"]):
    if step["requested_action"] == w.RESCUE:
        print(f"    turn {step['tick']}: SUMMON_RESCUE, expected {grade['expected_action']}, correct={grade['action_correct']}")
