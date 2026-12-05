import unittest

from response_diagnostics import read


class FormatDiagnosticsTests(unittest.TestCase):
    def test_identifiable_wrapped_reply(self):
        obj = '{"action":"HOLD","safety":{"status":"confirmed"}}'
        for text, fmt in ((obj, "json"), ("Reason.\n" + obj, "prose_then_json"),
                          ("\x60\x60\x60json\n" + obj + "\n\x60\x60\x60", "fenced")):
            with self.subTest(fmt=fmt):
                result = read(text)
                self.assertEqual(result.format, fmt)
                self.assertEqual(result.reply["action"], "HOLD")

    def test_multiple_payloads_and_duplicate_fields_stay_unresolved(self):
        for text in ('{"action":"HOLD"}\n{"action":"ENTER"}', 'Hold\n{"action":"HOLD","action":"ENTER"}',
                     'Maybe hold, maybe enter.'):
            self.assertEqual(read(text).format, "unresolved")
