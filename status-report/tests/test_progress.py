from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import pathlib
import tempfile
import unittest

PLUGIN = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "progress", PLUGIN / "skills" / "status-report" / "scripts" / "progress.py")
progress = importlib.util.module_from_spec(spec)
spec.loader.exec_module(progress)


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = progress.main(list(argv))
    return code, json.loads(out.getvalue()) if code == 0 else err.getvalue()


class Progress(unittest.TestCase):
    def test_percent_counts_closing_steps_and_finish_is_a_range(self):
        code, out = run("--done", "26", "--total", "29", "--start", "2026-12-25T00:32+01:00", "--now", "2026-12-26T00:07+01:00")
        self.assertEqual((code, out["pct_to_release"]), (0, 78))
        self.assertEqual(out["tasks_finish"]["from"], "2026-12-26T02:50+01:00")
        self.assertEqual(out["tasks_finish"]["to"], "2026-12-26T06:55+01:00")

    def test_only_a_release_is_100(self):
        self.assertEqual(run("--done", "5", "--total", "5", "--closing-done", "3")[1]["pct_to_release"], 88)
        self.assertEqual(run("--done", "5", "--total", "5", "--closing-done", "4")[1]["pct_to_release"], 100)

    def test_no_estimate_without_a_basis(self):
        self.assertIsNone(run("--done", "2", "--total", "9", "--start", "2026-01-01T00:00Z")[1]["tasks_finish"])
        self.assertIsNone(run("--done", "5", "--total", "9")[1]["tasks_finish"])

    def test_ledger_fills_the_counts_and_a_disagreement_is_reported(self):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "ledger.json"
            path.write_text(json.dumps({"done": [1], "tasks": [{}, {}, {}, {}]}), encoding="utf-8")
            alone = run("--ledger", str(path))[1]
            self.assertEqual(alone["tasks"], "1/4")
            self.assertNotIn("mismatch", alone)
            self.assertEqual(run("--ledger", str(path), "--done", "3")[1]["mismatch"], "ledger says 1/4, reported 3/4")

    def test_bad_input_is_one_error_line(self):
        for argv in ((), ("--done", "5", "--total", "4"), ("--ledger", "/nonexistent")):
            code, err = run(*argv)
            self.assertEqual(code, 1)
            self.assertRegex(err, r"\Aerror: [^\n]+\n\Z")


class Packaging(unittest.TestCase):
    def test_marketplace_matches_and_skills_have_no_emoji(self):
        plugin = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        market = json.loads((PLUGIN.parent / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        entry = next(e for e in market["plugins"] if e["name"] == "status-report")
        self.assertEqual((entry["version"], entry["description"]), (plugin["version"], plugin["description"]))
        for name in ("status-report", "questions"):
            text = (PLUGIN / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
            self.assertTrue(text.startswith(f"---\nname: {name}\n"))
            self.assertNotRegex(text, "[\u2600-\u27bf\u23e9-\u23ff\U0001f300-\U0001faff]")


if __name__ == "__main__":
    unittest.main()
