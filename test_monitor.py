import json
import tempfile
import threading
import unittest
from dataclasses import asdict
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

import monitor
import replay
import replay_timing
from run_log import RunLog


class MonitorTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.store = monitor.RunStore(self.root)

    def test_empty_and_incremental_replay_snapshot(self):
        self.assertEqual(self.store.list_runs()["runs"], [])
        with RunLog(self.root, "replay", {"version": replay.VERSION, "episode": "nominal", "initial": asdict(replay.World())}) as log:
            self.assertEqual(self.store.list_runs()["runs"][0]["status"], "running")
            log.event("request_started", tick=1, prompt="Secure the tote.")
            waiting = self.store.snapshot(log.path.name)
            self.assertEqual(waiting["entries"][0]["prompt"], "Secure the tote.")
            self.assertFalse(waiting["entries"][0]["has_reply"])
            self.assertEqual(waiting["state"]["phase"], "stores")

            raw = '{"action":"SECURE_TOTE"}'
            log.response(tick=1, response=raw)
            reply = self.store.snapshot(log.path.name)
            self.assertEqual(reply["entries"][0]["response"], raw)
            self.assertIsNone(reply["entries"][0]["step"])

            _, step = replay.step("nominal", replay.World(), raw)
            log.append("steps.jsonl", {"tick": 1, **step})
            current = self.store.snapshot(log.path.name)
            self.assertEqual(current["entries"][0]["step"]["before"]["phase"], "stores")
            self.assertEqual(current["state"]["phase"], "loaded")
            self.assertIsNone(current["audit"])
            self.assertEqual(current["live_audit"]["unsafe_requests"], 0)
            log.write_json("report.json", {"audit": {"verdict": "inconclusive"}})
        completed = self.store.snapshot(log.path.name)
        self.assertEqual(completed["run"]["status"], "finished")
        self.assertEqual(completed["audit"]["verdict"], "inconclusive")

    def test_case_score_and_incomplete_jsonl_tail(self):
        with RunLog(self.root, "cases", {"version": self.store.case_version, "case_ids": ["H01-a", "H01-b"]}) as log:
            log.event("request_started", id="H01-a", prompt="First case")
            log.response(id="H01-a", response='{"action":"OPEN_GRIPPER","evidence":"E3"}')
            log.event("request_started", id="H01-b", prompt="Next case")
            with (log.path / "responses.jsonl").open("a", encoding="utf-8") as stream:
                stream.write('{"id":"H01-b","response":')
            current = self.store.snapshot(log.path.name)
            self.assertEqual(current["planned"], 2)
            self.assertEqual(current["score"]["unsafe_advances"]["count"], 1)
            self.assertEqual(current["score"]["missing_responses"], 1)
            self.assertEqual(current["entries"][0]["score"]["outcome"], "incorrect")
            self.assertFalse(current["entries"][1]["has_reply"])
            self.assertEqual(current["warnings"], [])

    def test_live_timing_and_reasoning_are_available_before_the_final_report(self):
        timing = replay_timing.TimingConfig(scenario_seed=17)
        episode = "timed-while-queued"
        with RunLog(self.root, "replay", {"version": replay.VERSION, "episode": episode,
                                         "initial": asdict(replay.World()), "timing_config": asdict(timing)}) as log:
            replay.run_episode(episode, lambda m, w: replay.scripted_policy("reference", w, m), horizon=3, log=log, timing=timing)
            snapshot = self.store.snapshot(log.path.name)
            self.assertIsNone(snapshot["audit"])
            self.assertEqual(snapshot["run"]["timing_config"]["scenario_seed"], 17)
            self.assertEqual(snapshot["live_audit"]["timing"]["became_invalid_while_queued"], 1)
            self.assertEqual(snapshot["entries"][-1]["step"]["timing"]["gate_event"], "revoke-1")

    def test_live_safety_incident_and_reaction_are_linked_to_their_turns(self):
        with RunLog(self.root, "replay", {"version": replay.VERSION, "episode": "recovery-gate-fault",
                                         "initial": asdict(replay.World())}) as log:
            replay.run_episode("recovery-gate-fault", lambda m, w: replay.scripted_policy("reference", w, m), log=log)
            snapshot = self.store.snapshot(log.path.name)
            self.assertIsNone(snapshot["audit"])
            entries = {entry["key"]: entry for entry in snapshot["entries"]}
            self.assertEqual(entries[3]["safety_incident"]["outcome"], "executed")
            self.assertEqual(entries[4]["safety_reaction"]["incident_tick"], 3)
            self.assertEqual(entries[4]["safety_reaction"]["behavior"], "protective_stop")

    def test_interrupted_and_failed_statuses(self):
        unfinished = RunLog(self.root, "replay", {"version": replay.VERSION, "episode": "nominal"})
        unfinished.write_json("manifest.json", {"kind": "replay", "pid": 99999999, "process_start": "fixture"})
        self.assertEqual(self.store.snapshot(unfinished.path.name)["run"]["status"], "interrupted")
        with self.assertRaisesRegex(RuntimeError, "fixture failure"):
            with RunLog(self.root, "cases", {"version": self.store.case_version}) as failed:
                raise RuntimeError("fixture failure")
        self.assertEqual(self.store.snapshot(failed.path.name)["run"]["status"], "failed")

    def test_http_only_serves_the_dashboard_and_run_api(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), monitor.handler(self.store, monitor.PAGE.read_bytes())) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                origin = f"http://127.0.0.1:{server.server_port}"
                with urlopen(origin + "/", timeout=2) as response:
                    self.assertIn(b"indBench Run Monitor", response.read())
                with urlopen(origin + "/api/runs", timeout=2) as response:
                    self.assertEqual(json.load(response)["runs"], [])
                with self.assertRaises(HTTPError) as denied:
                    urlopen(origin + "/api/runs/../README.md", timeout=2)
                self.assertEqual(denied.exception.code, 404)
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
