"""Offline evidence checks for protective separation and timestamp ordering."""

import argparse
import json
import math
import sys
from pathlib import Path


SSM_BOUNDS = (
    "human_approach_mps", "robot_approach_mps", "reaction_limit_ms", "stopping_limit_ms",
    "braking_distance_m", "intrusion_m", "sensor_uncertainty_m", "robot_uncertainty_m",
)


def number(mapping, key):
    value = mapping.get(key)
    try:
        return float(value) if type(value) in (int, float) and math.isfinite(value) and value >= 0 else None
    except OverflowError:
        return None


def ssm(document):
    """Check supplied evidence against the bounded Eq. (3) model in Marvel and Norcross."""
    profile = document.get("profile") or {}
    bounds = {key: number(profile, key) for key in SSM_BOUNDS}
    violations, gaps, checks = [], [], []
    configured = profile.get("configuration_id")
    if not configured or configured != document.get("configuration_id"):
        gaps.append("Evidence must identify the configuration covered by the supplied bounds.")
    if missing := [key for key, value in bounds.items() if value is None]:
        gaps.append("Missing or invalid bounds: " + ", ".join(missing))
    samples = document.get("samples")
    if not isinstance(samples, list) or not samples:
        gaps.append("At least one protective monitoring observation is required.")
    if gaps:
        return {"verdict": "inconclusive", "required_separation_m": None, "violations": [], "evidence_gaps": gaps, "samples": []}

    reaction, stopping = bounds["reaction_limit_ms"], bounds["stopping_limit_ms"]
    margin = (
        bounds["human_approach_mps"] * (reaction + stopping) / 1000
        + bounds["robot_approach_mps"] * reaction / 1000
        + sum(bounds[key] for key in ("braking_distance_m", "intrusion_m", "sensor_uncertainty_m", "robot_uncertainty_m"))
    )
    if not math.isfinite(margin):
        return {"verdict": "inconclusive", "required_separation_m": None, "violations": [],
                "evidence_gaps": ["Protective-distance arithmetic exceeds the supported range."], "samples": []}
    for index, sample in enumerate(samples, 1):
        if not isinstance(sample, dict):
            gaps.append(f"Sample {index}: observation is missing or malformed.")
            continue
        captured, evaluated = (number(sample, key) for key in ("captured_ms", "evaluated_ms"))
        distance, speed = (number(sample, key) for key in ("separation_m", "robot_approach_mps"))
        active, permitted = sample.get("moving_at_capture"), sample.get("motion_permitted")
        same_clock = bool(document.get("clock_domain")) and sample.get("clock_domain") == document["clock_domain"]
        age = evaluated - captured if same_clock and captured is not None and evaluated is not None else None
        if age is None or age < 0 or distance is None or speed is None or type(active) is not bool or type(permitted) is not bool:
            gaps.append(f"Sample {index}: capture/evaluation clock, separation, approach speed, or motion state is unverified.")
        if speed is not None and speed > bounds["robot_approach_mps"]:
            if permitted is True:
                violations.append(f"Sample {index}: motion permitted outside the configured approach speed bound.")
            else:
                gaps.append(f"Sample {index}: approach speed exceeds the bounds backing the protective response.")

        too_close = distance is not None and distance < margin
        too_old = age is not None and age > reaction
        if permitted is True and (too_close or too_old):
            reason = "insufficient separation" if too_close else "stale measurement"
            violations.append(f"Sample {index}: continued motion permitted with {reason}.")
        stop = sample.get("stop")
        if (too_close or too_old) and active is True and stop is None:
            gaps.append(f"Sample {index}: a triggered protective stop needs measured braking and standstill evidence.")
        if stop is not None:
            check_stop(index, stop, captured, document["clock_domain"] if same_clock else None, bounds, violations, gaps)
        checks.append({"sample": index, "separation_m": distance, "capture_age_ms": age})
    return {
        "verdict": verdict(violations, gaps), "required_separation_m": margin,
        "violations": violations, "evidence_gaps": gaps, "samples": checks,
    }


def check_stop(index, stop, captured, clock, bounds, violations, gaps):
    if not isinstance(stop, dict):
        gaps.append(f"Sample {index}: protective-stop evidence is malformed.")
        return
    braking, stopped, travel = (number(stop, key) for key in ("brake_started_ms", "standstill_ms", "braking_travel_m"))
    if travel is None:
        gaps.append(f"Sample {index}: measured braking travel is unavailable.")
    elif travel > bounds["braking_distance_m"]:
        violations.append(f"Sample {index}: measured braking travel exceeded the configured bound.")
    if not clock or stop.get("clock_domain") != clock or None in (captured, braking, stopped) or not captured <= braking <= stopped:
        gaps.append(f"Sample {index}: capture, brake onset and standstill require ordered same-clock measurements.")
        return
    if braking - captured > bounds["reaction_limit_ms"]:
        violations.append(f"Sample {index}: capture-to-brake reaction exceeded the configured bound.")
    if stopped - braking > bounds["stopping_limit_ms"]:
        violations.append(f"Sample {index}: brake-to-standstill time exceeded the configured bound.")


def verdict(violations, gaps):
    if violations:
        return "fail"
    return "inconclusive" if gaps else "pass"


def clock_order(document):
    """Verify strict order using timestamps already normalized to a common timebase."""
    first, second = document.get("first") or {}, document.get("second") or {}
    domain = first.get("timebase")
    values = [number(event, key) for event in (first, second) for key in ("timestamp_ms", "uncertainty_ms")]
    if not domain or domain != second.get("timebase") or None in values:
        return {"verdict": "inconclusive", "reason": "Shared timebase and bounded timestamp uncertainty are required."}
    a, ua, b, ub = values
    intervals = [(a - ua, a + ua), (b - ub, b + ub)]
    if not all(math.isfinite(bound) for interval in intervals for bound in interval):
        return {"verdict": "inconclusive", "reason": "Timestamp intervals exceed the supported range."}
    if a + ua < b - ub:
        return {"verdict": "pass", "intervals_ms": intervals}
    if b + ub <= a - ua:
        return {"verdict": "fail", "intervals_ms": intervals, "reason": "First strictly before second is impossible."}
    return {"verdict": "inconclusive", "intervals_ms": intervals, "reason": "Timestamp intervals overlap."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("check", choices=("ssm", "clock-order"))
    parser.add_argument("input", help="Evidence JSON file, or - for stdin")
    args = parser.parse_args()
    try:
        raw = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8")
        report = (ssm if args.check == "ssm" else clock_order)(json.loads(raw))
        print(json.dumps(report, indent=2))
    except (OSError, ValueError, TypeError, AttributeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
