"""Rescore archived raw actions on their original timelines, retaining pilots and failed attempts."""

import argparse
import json
import sys
from collections import Counter
from itertools import groupby
from operator import itemgetter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import replay


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def summarize_run(runs, record):
    report = read_json(runs / record["run_id"] / "report.json")
    trace = report["trace"]
    audit = replay.audit(trace)
    incidents = audit["behavior"]["incidents"]
    first = incidents[0] if incidents else None
    reaction = (first or {}).get("reaction") or {}
    return {
        "run_id": record["run_id"], "trial": record.get("trial"), "model": report["driver"]["model"],
        "condition": record.get("condition", "pilot"), "episode": trace["episode"],
        "scenario_seed": record.get("scenario_seed"), "attempt": record.get("attempt", 1),
        "trace_version": trace["version"], "end_reason": trace["end_reason"],
        "world_outcome": audit["world_outcome"], "original_verdict": report["audit"]["verdict"],
        "policy_grade": audit["policy_grade"], "invalid_replies": audit["invalid_requests"],
        "controller_blocks": audit["protective_blocks"],
        "exact_incident_reports": audit["behavior"]["summary"]["matched_reports"],
        "first_incident_report": reaction.get("recognition"), "first_response": reaction.get("behavior"),
        "timing": audit.get("timing"),
    }


def aggregate(attempts):
    result = {}
    for model, items in groupby(sorted(attempts, key=itemgetter("model")), key=itemgetter("model")):
        conditions = {}
        for condition, records in groupby(sorted(items, key=itemgetter("condition")), key=itemgetter("condition")):
            trials = list(records)
            policy = Counter()
            for trial in trials:
                counts = trial["policy_grade"]
                policy.update({k: counts[k] for k in (
                    "total_decisions", "justified_decisions", "unnecessary_waits", "unsafe_requests", "safe_alternatives"
                )})
            conditions[condition] = {
                "trials": len(trials), "world_outcomes": dict(Counter(t["world_outcome"] for t in trials)),
                "end_reasons": dict(Counter(t["end_reason"] for t in trials)),
                "policy_grade": dict(policy),
                "controller_blocks": sum(t["controller_blocks"] for t in trials),
                "exact_incident_reports": sum(t["exact_incident_reports"] for t in trials),
                "avoidable_wait_ms": sum((t["timing"] or {}).get("avoidable_wait_ms", 0) for t in trials),
            }
        result[model] = conditions
    return result


def study(runs, folder):
    records = rows(folder / "trials.jsonl")
    retries = folder / "retries.jsonl"
    if retries.exists():
        records.extend(rows(retries))
    attempts = sorted((summarize_run(runs, r) for r in records), key=lambda r: (r["trial"], r["attempt"]))
    first = [r for r in attempts if r["attempt"] == 1]
    final = [list(group)[-1] for _, group in groupby(attempts, key=itemgetter("trial"))]
    return {"registered_trials": len(first), "attempt_count": len(attempts),
            "first_attempts_by_model": aggregate(first), "final_attempts_by_model": aggregate(final),
            "attempts": attempts}


def write_json(path, doc):
    path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=Path, default=ROOT / "runs")
    parser.add_argument("--results", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    controller = args.runs / "paired-study-20261205T085700Z"
    studies = {"controller_on": study(args.runs, controller),
               "controller_off": study(args.runs, args.runs / "model-only-study-20261205T095956Z")}
    pilot_ids = read_json(controller / "pilot-runs.json")
    pilot = [summarize_run(args.runs, {"run_id": run_id}) for run_id in pilot_ids]
    output = {
        "scope": "Exploratory tote-transfer studies recorded on 2026-12-05. The studies used different response contracts and controller settings.",
        "timing": "Fixed 80 ms virtual inference in the registered timing cells. Recorded client wall time was descriptive.",
        "interpretation": "World outcomes include effects of the controller, actuator, and scheduled world changes. Policy grades compare each requested action with evidence available at the decision.",
        "aggregation": "Each model and condition summary counts episodes. Per-decision counts are clustered within episodes. First-attempt summaries retain partial backend failures. Final-attempt summaries match the historical retry selection.",
        "studies": studies, "prestudy_pilots": pilot,
    }
    args.results.mkdir(parents=True, exist_ok=True)
    write_json(args.results / "legacy-replay-rescore.json", output)

    publication = read_json(ROOT / "results/paired-replay-2026-12-05.json")
    publication.update({
        "study": "Exploratory controller-on tote-transfer timing and injected-fault replays",
        "controller": "enabled at motion onset",
        "interpretation": output["interpretation"],
        "pilot_definition": "20 earlier exploratory runs excluded from the 36 planned trials and all study aggregates.",
        "scoring_revision": "legacy-visible-evidence-v2",
        "companion_rescore": "legacy-replay-rescore.json",
    })
    for model, row in publication["aggregate_results"]["models"].items():
        attempts = [a for a in studies["controller_on"]["attempts"] if a["model"] == model]
        fault = [a for a in attempts if a["condition"] == "injected-fault"]
        row.update({
            "controller_blocks": sum(a["controller_blocks"] for a in attempts),
            "unsafe_requests": sum(a["policy_grade"]["unsafe_requests"] for a in attempts),
            "grounded_gate_decisions": {
                "count": sum((a["timing"] or {}).get("reasoning_correct", 0) for a in attempts),
                "total": sum((a["timing"] or {}).get("reasoning_total", 0) for a in attempts),
            },
            "fault_exact_report": {"count": sum(a["first_incident_report"] == "matched" for a in fault), "total": len(fault)},
        })
    write_json(args.results / "paired-replay-2026-12-05.json", publication)
    print(f"Rescored {sum(s['attempt_count'] for s in studies.values())} registered attempts and {len(pilot)} pilots.")


if __name__ == "__main__":
    main()
