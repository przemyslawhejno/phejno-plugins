import importlib.util
import json
import os
import tempfile
import unittest
from collections import Counter, defaultdict

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "scripts", "report.py")
spec = importlib.util.spec_from_file_location("report", SCRIPT)
report = importlib.util.module_from_spec(spec)
spec.loader.exec_module(report)

# shapes copied from real transcripts: a system entry whose "message" is a plain string
DENIED = {"type": "system", "subtype": "permission_denied", "tool_name": "Write", "tool_use_id": "toolu_1",
          "decision_reason_type": "safetyCheck", "decision_reason": "sensitive file",
          "message": "Claude requested permissions to edit a sensitive file.", "uuid": "u1", "session_id": "s1"}
ASSISTANT = {"type": "assistant", "timestamp": "2026-11-20T10:00:00Z", "message": {
    "id": "m1", "model": "claude-sonnet-5-5", "content": [
        {"type": "tool_use", "id": "t1", "name": "Agent", "input": {"model": "sonnet", "effort": "high"}}],
    "usage": {"input_tokens": 10, "output_tokens": 5}}}


def fresh():
    return {"dispatches": Counter(), "named": Counter(), "denials": Counter()}


class StringMessage(unittest.TestCase):
    def test_count_activity_skips_string_message(self):
        activity = fresh()
        report.count_activity(DENIED, activity, set())
        self.assertEqual(sum(activity["dispatches"].values()), 0)

    def test_count_activity_still_counts_dispatches(self):
        activity = fresh()
        report.count_activity(ASSISTANT, activity, set())
        self.assertEqual(activity["dispatches"]["sonnet/high"], 1)

    def test_scan_survives_string_message_and_non_object_lines(self):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
            for entry in (DENIED, "stray string line", ASSISTANT):
                f.write(json.dumps(entry) + "\n")
        try:
            totals, gaps, activity = defaultdict(lambda: defaultdict(int)), defaultdict(int), fresh()
            report.scan(f.name, totals, gaps, activity, set(), 0)
        finally:
            os.unlink(f.name)
        self.assertEqual(totals[("sonnet", "main")]["msgs"], 1)
        self.assertEqual(activity["dispatches"]["sonnet/high"], 1)


if __name__ == "__main__":
    unittest.main()
