"""The herdr manifest, read as text: Python 3.9 has no `tomllib`."""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

import helpers  # noqa: F401  (puts scripts/ on the path)

import asystent

PLUGIN = Path(__file__).resolve().parents[1]


def manifest() -> dict:
    """The top keys and each `[[table]]`; every value in the file is also valid JSON."""
    top: dict = {}
    table = top
    for line in (PLUGIN / "herdr-plugin.toml").read_text(encoding="utf-8").splitlines():
        header = re.fullmatch(r"\[\[(\w+)\]\]", line)
        if header:
            table = {}
            top.setdefault(header[1], []).append(table)
        elif line and not line.startswith("#"):
            key, value = line.split(" = ", 1)
            table[key] = json.loads(value)
    return top


def script(*arguments: str) -> list[str]:
    return ["python3", "scripts/asystent.py", *arguments]


class ManifestTest(unittest.TestCase):
    def test_the_plugin_names_itself_with_the_version_of_the_claude_plugin(self):
        found = manifest()
        claude = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text("utf-8"))
        self.assertEqual(
            {key: found[key] for key in
             ("id", "name", "version", "min_herdr_version", "platforms")},
            {"id": "phejno.asystent", "name": "asystent", "version": claude["version"],
             "min_herdr_version": "0.9.5", "platforms": ["linux"]})

    def test_the_action_the_startup_hook_and_the_popup_run_the_command_line(self):
        found = manifest()
        [action], [startup], [pane] = found["actions"], found["startup"], found["panes"]
        self.assertEqual((action["id"], action["command"]),
                         ("open", script("focus", "--assistant")))
        self.assertEqual(startup, {"command": script("notifier", "--detach")})
        self.assertEqual(
            {key: pane[key] for key in ("id", "placement", "width", "height", "command")},
            {"id": "register", "placement": "popup", "width": "80%", "height": "60%",
             "command": script("table", "--follow")})
        for entry in (action, startup, pane):
            _, path, *arguments = entry["command"]
            self.assertTrue((PLUGIN / path).is_file(), path)
            asystent.parser().parse_args(arguments)  # exits on an argument it does not know

    def test_the_readme_binds_keys_to_what_the_manifest_declares(self):
        readme = (PLUGIN / "README.md").read_text(encoding="utf-8")
        found = manifest()
        self.assertIn(f'command = "{found["id"]}.{found["actions"][0]["id"]}"', readme)
        self.assertIn(f'--plugin {found["id"]} --entrypoint {found["panes"][0]["id"]}', readme)


if __name__ == "__main__":
    unittest.main()
