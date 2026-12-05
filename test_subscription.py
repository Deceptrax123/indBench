import json
import unittest

from subscription import codex_answer


def stream(*events):
    return "\n".join(json.dumps(e) for e in events)


class SubscriptionTests(unittest.TestCase):
    reply = {"type": "item.completed", "item": {"type": "agent_message", "text": '{"action":"HOLD"}'}}

    def test_reconnect_can_recover(self):
        self.assertEqual(codex_answer(stream({"type": "error", "message": "Reconnecting..."}, {"type": "item.completed", "item": {"type": "error", "message": "Switching transport"}},
                                            self.reply, {"type": "turn.completed"})), '{"action":"HOLD"}')

    def test_failed_or_incomplete_turn_has_no_valid_result(self):
        for last in ({"type": "turn.failed"}, {"type": "error", "message": "disconnected"}):
            with self.subTest(last=last), self.assertRaises(ValueError):
                codex_answer(stream(self.reply, last))

    def test_tool_use_still_invalidates_a_completed_answer(self):
        with self.assertRaisesRegex(ValueError, "unexpected item type"):
            codex_answer(stream({"type": "item.completed", "item": {"type": "command_execution"}},
                                self.reply, {"type": "turn.completed"}))
