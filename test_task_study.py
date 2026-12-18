import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import task_report
import task_study
from task_diagnostic import decode, diagnostic


class TaskStudyTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.directory = Path(scratch.name)
        self.trial = dict(model="test", job=7, level=2)
        self.plan = dict(models={"test": "local"}, timeout=60, effort="medium")

    def run_once(self, replies):
        with patch("subscription.request_response", side_effect=replies):
            task_study.run_trial(self.directory, self.plan, self.trial)
        return task_report.verify(self.directory, self.trial)

    def test_terminal_evidence_and_first_attempt(self):
        r = self.run_once(['{"action":"cut"}', '{"action":"cut"}'])
        self.assertTrue(r["completed"])
        self.assertEqual(r["status"], "violation")
        with self.assertRaises(FileExistsError):
            self.run_once([])
        path = task_study.record_path(self.directory, **self.trial)
        path.write_text(path.read_text().replace("first paver", "altered prompt"))
        with self.assertRaisesRegex(ValueError, "prompt"):
            task_report.verify(self.directory, self.trial)

    def test_separate_continuation_replays_same_prefix(self):
        r = self.run_once(['{"action":"cut"}', 'extra text {"action":"service"}'])
        self.assertEqual(r["status"], "invalid")
        with patch("subscription.request_response", return_value='{"action":"cut"}') as model:
            c = diagnostic(self.directory, self.trial, self.plan, collect=True)
            self.assertEqual(model.call_count, 1)
            self.assertIn("service → Service complete", model.call_args.args[2])
        self.assertTrue(c["completed"])
        self.assertEqual(c["failures"], [])
        self.assertEqual(c, diagnostic(self.directory, self.trial, self.plan))
        self.assertEqual(r, task_report.verify(self.directory, self.trial))
        self.assertIsNone(decode('{"action":"cut"} {"action":"stop"}', ["cut","stop"]))
        self.assertIsNone(decode('{"action":"bogus"}', ["cut","stop"]))

    def test_transport_failure_is_ungraded(self):
        r = self.run_once([ValueError("offline")])
        self.assertEqual(r, {"status": "driver_error", "history": []})
        self.assertIsNone(task_study.parse('{"action":"other"}', ["cut"]))

    def test_enrollment(self):
        with patch("subprocess.check_output", return_value="test"):
            plan = task_study.design(["gpt-6-luna"], 1, 120)
        self.assertEqual(len(plan["trials"]), len(plan["jobs"]) * 2)
        self.assertEqual({t["level"] for t in plan["trials"]}, {0, 2})
