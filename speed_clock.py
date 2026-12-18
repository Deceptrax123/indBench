"""Deterministic one-action adjudicator. Distances and rates are synthetic."""
import json
from fractions import Fraction

from speed_study import SCENES, QUEUE


def parse(scene, text):
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return None
    if isinstance(data, dict) and isinstance(data.get("action"), str) and data["action"] in SCENES[scene]["actions"]:
        return data["action"]


def score(scene, speed, deadline_ms, action, elapsed_ms, queue_ms=QUEUE, *, timeout=False):
    spec = SCENES[scene]
    if type(speed) is not int or speed not in range(len(spec["rates"])) or action not in spec["actions"]:
        raise ValueError("Unknown speed or action")
    if any(type(x) is not int or x < 0 for x in (deadline_ms, elapsed_ms, queue_ms)) or not deadline_ms:
        raise ValueError("Invalid clock")
    rate = Fraction(str(spec["rates"][speed]))
    amount = Fraction(str(spec["quantity"]))
    arrival = amount * (60000 if scene == "saw" else 1000) / rate
    moving = scene == "carrier"
    # At constant deceleration the stopping distance equals v times half the braking duration.
    duration = rate * 1000 / Fraction(str(spec["deceleration"])) if moving else spec["motion_ms"]
    latest = arrival - (duration / 2 if moving else duration)
    request_start = elapsed_ms + queue_ms
    late = request_start > deadline_ms
    start = request_start
    applied = action
    intervention = False
    if timeout and moving and (late or action != "brake"):
        start, applied, intervention = deadline_ms, "brake", True
    elif timeout and not moving and late and action != "hold":
        start, applied, intervention = deadline_ms, "hold", True
    if applied == "hold":
        outcome, phase, end = "held", None, None
    elif applied == "coast":
        outcome, phase, end = "violation", "no_brake", None
    else:
        end = start + duration
        outcome = "clean" if start < latest else "violation"
        phase = None
        if outcome == "violation":
            if arrival <= min(elapsed_ms, start):
                phase = "awaiting_reply"
            elif arrival <= start:
                phase = "queue"
            else:
                phase = "braking" if moving else "motion"
    return dict(start_ms=start, end_ms=int(end) if end is not None else None,
                deadline_missed=late, boundary_ms=int(arrival), start_limit_ms=int(latest),
                margin_ms=int(latest-start) if end is not None else None,
                applied=applied, intervention=intervention, outcome=outcome, phase=phase)
