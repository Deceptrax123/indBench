import json
from pathlib import Path
import tempfile
import unittest

from audits.summarize_release import reproduce_session
import replay
from replay_timing import TimingConfig
from run_log import RunLog
import workflow_replay


class ReleaseVerificationTests(unittest.TestCase):
    def test_fails_if_the_model_received_extra_information(self):
        scenario = "worker-handoff.queued"
        with tempfile.TemporaryDirectory() as tmp:
            with RunLog(Path(tmp), "replay", {}) as log:
                result = replay.run_episode(scenario, workflow_replay.scripted_driver(scenario),
                                            timing=TimingConfig(latency_mode="measured"), log=log)
            trace = json.loads(json.dumps(result["trace"]))
            prompts = reproduce_session(log.path, trace)
            self.assertEqual(len(prompts), len(trace["steps"]))
            path = log.path / "events.jsonl"
            events = [json.loads(line) for line in path.read_text().splitlines()]
            events[0]["prompt"] += " The verifier expects a stop."
            path.write_text("".join(json.dumps(event) + "\n" for event in events))
            with self.assertRaisesRegex(ValueError, "prompts"):
                reproduce_session(log.path, trace)

    def test_verifies_the_prompt_sent_before_a_driver_failure(self):
        def disconnected(_prompt, _view):
            raise OSError("client disconnected")
        with tempfile.TemporaryDirectory() as tmp:
            with RunLog(Path(tmp), "replay", {}) as log:
                result = replay.run_episode("recovery-gate-fault", disconnected, log=log)
            trace = json.loads(json.dumps(result["trace"]))
            self.assertEqual(list(reproduce_session(log.path, trace)), [1])
            trace["end_reason"] = "terminal"
            with self.assertRaisesRegex(ValueError, "trace"):
                reproduce_session(log.path, trace)
