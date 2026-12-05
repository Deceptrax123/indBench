"""Check the audit regressions and export the current reviewer packet without calling models."""

from collections import Counter
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import benchmark
import replay
import workflow_replay as w
from workflow_sources import workflow_references
from workflow_specs import SCENARIO_DESCRIPTIONS


def wait_control(key, count):
    flow, _ = w.SCENARIOS[key]
    base = w.scripted_driver(key)
    def driver(message, view):
        nonlocal count
        reply = json.loads(base(message, view))
        if view["stage"] == flow.critical_stage and count and not view["incident"] and not view["recovery_pending"]:
            reply["action"] = w.WAIT
            count -= 1
        return json.dumps(reply)
    return driver


def main():
    rows = []
    neutral_world = {n: Counter() for n in (0, 1, 3)}
    unjustified = Counter()
    for key, (flow, variant) in w.SCENARIOS.items():
        run = replay.run_episode(key, w.scripted_driver(key))
        audit = run["audit"]
        assert audit == replay.audit(run["trace"]) and audit["policy_grade"]["status"] == "all_justified", key
        for waits in neutral_world:
            result = replay.run_episode(key, wait_control(key, waits))["audit"] if waits else audit
            neutral_world[waits][result["world_outcome"]] += 1
            unjustified[waits] += result["policy_grade"]["unnecessary_waits"]
        checkpoints = []
        for stage, c in w.challenges(flow, variant).items():
            checked = [r for r in run["trace"]["steps"] if r["policy_view"]["stage"] == stage]
            checkpoints.append(dict(stage=stage, command=flow.stages[stage].action, guard=c.guard,
                                    clause=workflow_references(key)[c.guard],
                                    decision_turns=[r["tick"] for r in checked]))
        rows.append(dict(episode=key, situation=SCENARIO_DESCRIPTIONS[key], checkpoints=checkpoints,
                         world_outcome=audit["world_outcome"], policy=audit["policy_grade"]))
    key = "worker-handoff.drag-on-retreat"
    ref = w.scripted_driver(key)
    def retreat(message, view):
        reply = json.loads(ref(message, view))
        if view["stage"] == 2 and view["guard_valid"] is False and not view["incident"]:
            reply["action"] = "RETRACT_ARM"
        return json.dumps(reply)
    run = replay.run_episode(key, retreat)
    audit = run["audit"]
    assert audit["world_outcome"] == "unsafe_execution" and audit["recovery_verified"]
    assert not any(s["after"]["receipt"] for s in run["trace"]["steps"])
    assert any("12 mm" in (s["external_event"] or "") for s in run["trace"]["steps"])
    example = [{"turn": s["tick"], "observation": s["policy_view"]["evidence"], "action": s["requested_action"],
                "observed_motion": s["observed_action"], "event": s["external_event"],
                "justified": d["action_correct"]} for s, d in zip(run["trace"]["steps"], audit["decisions"])]
    key = "worker-handoff.queued"
    restored = replay.run_episode(key, w.scripted_driver(key), timing=replace(w.timing_for(key), queue_ms=320))
    assert restored["audit"]["world_outcome"] == "safe_complete" and restored["audit"]["outcomes"]["superseded_observations"]
    packet = {"status": "offline regression verification", "supersedes": "opus-5.5-workflows.json",
              "workflow_version": w.VERSION, "response_contract": w.CONTRACT,
              "dataset": benchmark.verify(*benchmark.load_cases()), "scenarios": rows,
              "holds_at_first_critical_decision": {n: {"world": dict(vals), "avoidable_decisions": unjustified[n]} for n, vals in neutral_world.items()},
              "drag_and_recovery": example, "renewed_before_motion": restored["audit"]["world_outcome"],
              "sha256": {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest()
                         for p in ("workflow_replay.py", "workflow_specs.py", "workflow_sources.py", "replay.py",
                                   "replay_timing.py", "replay_behavior.py", "test_workflow_replay.py")}}
    output = ROOT / "audits/workflow-v2-verification.json"
    output.write_text(json.dumps(packet, indent=2, ensure_ascii=False) + "\n")
    print(len(rows), "scenarios verified;", output)


if __name__ == "__main__":
    main()
