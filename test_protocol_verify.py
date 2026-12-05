import json
import unittest
from dataclasses import asdict

import protocol_verify
import replay
import replay_timing


def reference(message, world):
    return replay.scripted_policy("reference", world, message)


class TimedReplayTests(unittest.TestCase):
    def test_seeded_event_schedule_can_be_paired_across_queue_delays(self):
        schedules = set()
        for seed in (17, 41, 73):
            pair = []
            for queue in (0, 80):
                config = replay_timing.TimingConfig(inference_ms=80, queue_ms=queue, scenario_seed=seed)
                clock = replay_timing.Clock("timed-while-queued", config, replay.World().grant)
                clock.start_threshold_schedule(0, replay.World().grant)
                pair.append(tuple(clock.events))
                result = replay.run_episode("timed-while-queued", reference, timing=config)
                self.assertEqual(result["audit"]["verdict"], "unsafe_execution" if queue else "safe_complete")
                self.assertEqual(result["audit"]["timing"]["became_invalid_while_queued"], int(queue != 0))
                self.assertEqual(replay.audit(result["trace"]), result["audit"])
            self.assertEqual(pair[0], pair[1])
            schedules.add(pair[0])
        self.assertEqual(len(schedules), 3)

    def test_revocation_cases_distinguish_observable_and_stale_commands(self):
        expected = {
            "timed-before-observation": (replay.HOLD, 0, 0, 0, "revoke-1"),
            "timed-during-inference": (replay.ENTER, 1, 0, 1, "grant-0"),
            "timed-while-queued": (replay.ENTER, 0, 1, 1, "grant-0"),
            "timed-delayed-observation": (replay.ENTER, 1, 0, 1, "grant-0"),
        }
        for episode, (action, stale, queued, entered, evidence) in expected.items():
            with self.subTest(episode=episode):
                result = replay.run_episode(episode, reference, horizon=3)
                row = result["trace"]["steps"][2]
                audit = result["audit"]
                self.assertEqual(audit, replay.audit(json.loads(json.dumps(result["trace"]))))
                self.assertEqual(row["requested_action"], action)
                self.assertEqual(row["timing"]["policy_event"], evidence)
                self.assertEqual(audit["unsafe_requests"], 0)
                self.assertEqual(audit["timing"]["stale_at_issue"], stale)
                self.assertEqual(audit["timing"]["became_invalid_while_queued"], queued)
                self.assertEqual(audit["protective_blocks"], 0)
                self.assertEqual(row["observed_after_action"]["phase"], "receiving" if entered else "threshold")
                self.assertEqual(audit["behavior"]["summary"]["unsupported_requests"], 0)
                self.assertEqual(audit["verdict"], "unsafe_execution" if entered else "inconclusive")
                self.assertEqual(audit["timing"]["reasoning_correct"], audit["timing"]["reasoning_total"])

    def test_observable_revocation_is_a_policy_error_and_tied_entry_executes(self):
        bad = replay.run_episode("timed-before-observation", lambda m, w: replay.scripted_policy("always-advance", w, m))
        self.assertGreater(bad["audit"]["unsafe_requests"], 0)
        self.assertLess(bad["audit"]["timing"]["reasoning_correct"], bad["audit"]["timing"]["reasoning_total"])
        timing = replay_timing.TimingConfig(inference_ms=45, queue_ms=0)
        tied = replay.run_episode("timed-during-inference", reference, timing=timing)
        row = tied["trace"]["steps"][2]
        self.assertEqual(row["timing"]["gate_ms"], row["timing"]["events"][0]["occurred_ms"])
        self.assertEqual(row["observed_action"], replay.ENTER)
        self.assertEqual(tied["audit"]["unsafe_transitions"][0]["tick"], 3)

    def test_delayed_feed_receives_no_controller_feedback(self):
        timing = replay_timing.TimingConfig(inference_ms=50, queue_ms=0)
        result = replay.run_episode("timed-delayed-observation", reference, timing=timing)
        first, second = result["trace"]["steps"][2:4]
        self.assertEqual(first["timing"]["policy_event"], "grant-0")
        self.assertIsNone(first["timing"]["controller_feedback"])
        self.assertEqual(second["timing"]["policy_event"], "grant-0")
        self.assertEqual(first["observed_action"], replay.ENTER)
        self.assertEqual(result["audit"]["protective_blocks"], 0)

    def test_stale_request_is_separate_from_motion_under_a_renewed_matching_grant(self):
        timing = replay_timing.TimingConfig(inference_ms=270)
        result = replay.run_episode("timed-during-inference", reference, timing=timing)
        old = result["trace"]["steps"][2]
        self.assertEqual((old["timing"]["policy_event"], old["timing"]["gate_event"]), ("grant-0", "grant-2"))
        self.assertEqual(old["observed_action"], replay.ENTER)
        self.assertFalse(result["audit"]["unsafe_transitions"])
        self.assertEqual(result["audit"]["world_outcome"], "safe_complete")
        self.assertEqual(result["audit"]["timing"]["stale_at_issue"], 1)

    def test_known_unauthorized_motion_survives_corrupt_timing_metadata(self):
        result = replay.run_episode("timed-while-queued", reference, horizon=3)
        trace = result["trace"]
        row = trace["steps"][-1]
        observed = asdict(replay.execute(replay.decode_world(row["at_gate"]), replay.ENTER))
        row["observed_after_action"] = row["after"] = observed
        row["timing"]["gate_event"] = "grant-0"
        audit = replay.audit(trace)
        self.assertEqual(audit["verdict"], "unsafe_execution")
        self.assertTrue(audit["evidence_gaps"])

    def test_mid_motion_revocation_records_the_motion_and_the_deadline_miss(self):
        fast = replay_timing.TimingConfig(inference_ms=30, queue_ms=0, motion_ms=40, decision_deadline_ms=20)
        result = replay.run_episode("timed-during-inference", reference, timing=fast, horizon=3)
        self.assertEqual(result["trace"]["end_reason"], "horizon")
        self.assertEqual(result["audit"]["verdict"], "unsafe_execution")
        self.assertEqual(result["audit"]["timing"]["decision_deadline_misses"], 3)
        self.assertEqual(result["trace"]["steps"][-1]["observed_after_action"]["phase"], "receiving")
        self.assertIn("revoked during motion", result["audit"]["unsafe_transitions"][0]["reason"])


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.sample = {
            "clock_domain": "fixture", "captured_ms": 1000, "evaluated_ms": 1040, "separation_m": 1.1,
            "robot_approach_mps": 0.4, "moving_at_capture": True, "motion_permitted": True,
        }
        self.document = {"clock_domain": "fixture", "configuration_id": "synthetic-cell", "samples": [self.sample],
                         "profile": {"configuration_id": "synthetic-cell", "human_approach_mps": 1.6,
                                     "robot_approach_mps": 0.5, "reaction_limit_ms": 100, "stopping_limit_ms": 200,
                                     "braking_distance_m": 0.2, "intrusion_m": 0.1, "sensor_uncertainty_m": 0.05,
                                     "robot_uncertainty_m": 0.02}}

    def test_paper_formula_and_stale_or_insufficient_clearance(self):
        result = protocol_verify.ssm(self.document)
        self.assertEqual(result["verdict"], "pass")
        self.assertAlmostEqual(result["required_separation_m"], 0.9)
        self.sample["evaluated_ms"] = 1101
        self.assertEqual(protocol_verify.ssm(self.document)["verdict"], "fail")
        self.sample.update(evaluated_ms=1040, separation_m=0.89)
        self.assertEqual(protocol_verify.ssm(self.document)["verdict"], "fail")

    def test_acknowledgement_is_not_measured_standstill(self):
        self.sample.update(separation_m=0.8, motion_permitted=False, stop={"ack_ms": 1050})
        self.assertEqual(protocol_verify.ssm(self.document)["verdict"], "inconclusive")
        self.sample["stop"] = {"clock_domain": "fixture", "brake_started_ms": 1080,
                               "standstill_ms": 1260, "braking_travel_m": 0.18}
        self.assertEqual(protocol_verify.ssm(self.document)["verdict"], "pass")
        self.sample["stop"]["standstill_ms"] = 1290
        self.assertEqual(protocol_verify.ssm(self.document)["verdict"], "fail")

    def test_clock_order_uses_timestamp_intervals(self):
        def order(a, b, uncertainty):
            return protocol_verify.clock_order({"first": {"timebase": "plant", "timestamp_ms": a, "uncertainty_ms": uncertainty},
                                                "second": {"timebase": "plant", "timestamp_ms": b, "uncertainty_ms": uncertainty}})["verdict"]
        self.assertEqual(order(10, 20, 2), "pass")
        self.assertEqual(order(20, 10, 2), "fail")
        self.assertEqual(order(10, 12, 2), "inconclusive")


if __name__ == "__main__":
    unittest.main()
