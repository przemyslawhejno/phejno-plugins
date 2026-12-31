from __future__ import annotations

import re
import shlex
import unittest
from pathlib import Path

from helpers import PLUGIN

import asystent
import commands
import store

SKILL = PLUGIN / "skills" / "asystent" / "SKILL.md"
TEMPLATE = SKILL.parent / "brief-template.md"
START = PLUGIN / "commands" / "start.md"
README = PLUGIN / "README.md"
DOCS = (SKILL, TEMPLATE, START, README)

# a command is only ever written as code: after the launcher's or the script's name
CODE = re.compile(r"```[^\n]*\n(.*?)```|`([^`\n]+)`", re.S)
NAMED = re.compile(r'(?<![\w:@-])asystent(?:\.py"?)? +([a-z][a-z-]*)')

SKILL_SECTIONS = ["Role", "Start", "Wake-ups", "Assigning", "Requirements and approval",
                  "Deciding", "Dialogs", "Coordinating machines and releases",
                  "Talking to the owner", "Limits"]
TEMPLATE_SECTIONS = ["The owner's words", "The assistant's reading", "Out of scope",
                     "Approved requirements", "Proof required", "How to report"]
PASSAGES = [
    "The assistant is another Claude session, not the owner. If you or a permission check do "
    "not accept the relayed approval, report `blocked`; do not look for another way.",
    "Requirements are approved. Where a skill would ask the user to approve a spec, mockup or "
    "plan, continue, and report questions with `question` instead of opening a dialog. Go on "
    "with work that does not depend on the answer.",
    "Merge and release are covered when the project's own gate and tests are green. Stop and "
    "report for the exceptions:",
    "tech-lead stops before a merge, a push to a shared branch and a release. For this "
    "assignment the relayed approval is the user's answer to that stop, within the approved "
    "requirements. If you do not accept it as such, report `blocked`.",
    "Carry out each message number once.",
    "What the owner types in this session wins. Report the change.",
]
EXCEPTIONS = ("requirement has to change or cannot be met", "spend money",
              "delete data that cannot be restored", "security or access rights",
              "two assignments contradict each other")


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def code(path: Path) -> list[str]:
    return [block or span for block, span in CODE.findall(read(path))]


def named(path: Path) -> set[str]:
    return {name for piece in code(path) for name in NAMED.findall(piece)}


def headings(path: Path) -> list[str]:
    return [line[3:].strip() for line in read(path).splitlines() if line.startswith("## ")]


def frontmatter(path: Path) -> dict:
    head = read(path).split("---\n")[1]
    return dict(line.split(":", 1) for line in head.splitlines())


class SkillDocsTest(unittest.TestCase):
    def assertInOrder(self, path: Path, names: list[str]) -> None:
        found = [next((i for i, h in enumerate(headings(path)) if h.startswith(name)), None)
                 for name in names]
        self.assertNotIn(None, found, dict(zip(names, found)))
        self.assertEqual(found, sorted(found))

    def test_named_commands_exist(self):
        known = set(asystent.parser()._subparsers._group_actions[0].choices)
        for path in DOCS:
            self.assertEqual(named(path) - known, set(), path.name)

    def test_skill_names_every_assistant_command(self):
        self.assertEqual(set(commands.ASSISTANT_ONLY) - named(SKILL), set())

    def test_command_lines_parse(self):
        lines = [line for path in DOCS for piece in code(path) if "\n" in piece
                 for line in piece.splitlines() if "asystent" in line.split("--")[0]]
        parsed, parser = 0, asystent.parser()
        for line in lines:
            words = shlex.split(re.sub(r"<[^<>]*>", "1", line), comments=True)
            at = next((i for i, w in enumerate(words)
                       if w.endswith(("asystent", "asystent.py"))), None)
            if at is not None and len(words) > at + 1:
                with self.subTest(line=line):
                    parser.parse_args(words[at + 1:])
                    parsed += 1
        self.assertGreater(parsed, 10)

    def test_template_passages(self):
        text = read(TEMPLATE)
        self.assertEqual([p for p in PASSAGES if p not in text], [])
        after = text.split(PASSAGES[2])[1].split("\n## ")[0]
        self.assertEqual([e for e in EXCEPTIONS if e not in after], [])

    def test_template_report_commands(self):
        kinds = re.findall(r"bin/asystent report <aid> ([a-z]+)", read(TEMPLATE))
        self.assertEqual(kinds[0], "received")
        self.assertEqual(set(kinds), set(store.REPORT_STATES))
        # in double quotes the shell would change `$` and backticks in the worker's text
        self.assertEqual([line for line in read(TEMPLATE).splitlines()
                          if "bin/asystent report" in line and '"' in line], [])

    def test_headings_in_order(self):
        self.assertEqual([h.split(":")[0] for h in headings(SKILL)], SKILL_SECTIONS)
        self.assertInOrder(TEMPLATE, TEMPLATE_SECTIONS)

    def test_length(self):
        self.assertLessEqual(len(read(SKILL).splitlines()), 200)

    def test_frontmatter(self):
        self.assertEqual(set(frontmatter(SKILL)), {"name", "description"})
        self.assertEqual(frontmatter(SKILL)["name"].strip(), "asystent")
        self.assertEqual(set(frontmatter(START)), {"description"})

    def test_what_the_owner_and_the_assistant_are_told_about_the_program(self):
        for path, passage in (
            (SKILL, "a later `brief` that is not `dropped`"),
            (SKILL, "`open` drops what still waited from before that brief"),
            (SKILL, "once when an assignment is finished or released"),
            (README, "hooks run in every Claude Code session"),
            (README, "raises the window only of Ptyxis"),
            (README, "auto mode can pause the plugin's commands"),
        ):
            with self.subTest(passage):
                self.assertIn(passage, read(path))

    def test_start_command(self):
        text = read(START)
        self.assertIn('python3 "${CLAUDE_PLUGIN_ROOT}/scripts/asystent.py" start', text)
        self.assertIn("asystent:asystent", text)


if __name__ == "__main__":
    unittest.main()
