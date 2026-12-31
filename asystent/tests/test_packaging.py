from __future__ import annotations

import inspect
import json
import re
import unittest
from pathlib import Path

from helpers import SCRIPTS

import asystent
import waiter

PLUGIN = Path(__file__).resolve().parent.parent
ROOT = PLUGIN.parent
DESC = (
    "One Claude Code session in herdr as your assistant: it delegates work to other sessions, "
    "relays your approvals and answers, watches them and brings you only what needs you"
)


def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


class PackagingTests(unittest.TestCase):
    def test_plugin_json(self):
        d = load(PLUGIN / ".claude-plugin" / "plugin.json")
        self.assertEqual(d["name"], "asystent")
        self.assertEqual(d["description"], DESC)
        self.assertEqual(d["version"], "0.1.0")
        self.assertEqual(d["author"]["name"], "Przemyslaw Hejno")

    def test_marketplace_entry_matches_plugin(self):
        p = load(PLUGIN / ".claude-plugin" / "plugin.json")
        m = load(ROOT / ".claude-plugin" / "marketplace.json")
        entry = [e for e in m["plugins"] if e["name"] == "asystent"]
        self.assertEqual(len(entry), 1)
        self.assertEqual(entry[0]["source"], "./asystent")
        self.assertEqual(entry[0]["version"], p["version"])
        self.assertEqual(entry[0]["description"], p["description"])

    def test_hooks_run_existing_commands_and_outlast_the_waiter(self):
        hooks = load(PLUGIN / "hooks" / "hooks.json")["hooks"]
        self.assertEqual(set(hooks), {"SessionStart", "UserPromptSubmit", "Stop"})
        self.assertEqual(hooks["SessionStart"][0]["matcher"], "startup|resume|clear|compact")
        wait = inspect.signature(waiter.wait).parameters["max_s"].default
        script = str(Path(SCRIPTS) / "asystent.py")
        ran = {}
        for event, [group] in hooks.items():
            for hook in group["hooks"]:
                self.assertEqual(hook["type"], "command")
                found = re.fullmatch(
                    r'python3 "\$\{CLAUDE_PLUGIN_ROOT\}/scripts/asystent\.py" (hook-[a-z-]+)',
                    hook["command"])
                self.assertIsNotNone(found, hook["command"])
                command = asystent.parser().parse_args([found[1]]).command
                ran.setdefault(event, []).append(command)
                if command == "hook-arm":
                    self.assertIs(hook["asyncRewake"], True)
                    self.assertEqual(hook["timeout"], 28800)
                    self.assertGreater(hook["timeout"], wait)
                else:
                    self.assertNotIn("asyncRewake", hook)
        self.assertTrue(Path(script).is_file())
        self.assertEqual(ran, {"SessionStart": ["hook-session-start", "hook-arm"],
                               "UserPromptSubmit": ["hook-arm"], "Stop": ["hook-arm"]})


if __name__ == "__main__":
    unittest.main()
