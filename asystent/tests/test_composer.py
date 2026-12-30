from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import composer  # noqa: E402

RESET = "\x1b[0m"
DIM = "\x1b[2m"
GREY = "\x1b[38;2;136;136;136m"
RULE = RESET + GREY + "─" * 60
PROMPT = "❯\u00a0"
STATUS = [RESET + "  Opus | ctx:14%", "  ⏵⏵ auto mode on (shift+tab to cycle)"]


def screen(*rows: str, above: tuple[str, ...] = ()) -> str:
    return "\r\n".join([*above, RULE, *rows, RULE, *STATUS]) + "\r\n"


def fixture(name: str) -> str:
    return (HERE / "fixtures" / name).read_bytes().decode("utf-8")


class ComposerTest(unittest.TestCase):
    def assert_composer(self, ansi: str, state: str, content: str | None) -> None:
        self.assertEqual((composer.classify(ansi), composer.text(ansi)), (state, content))

    def test_empty(self) -> None:
        for row in (PROMPT, "❯", RESET + GREY + PROMPT + RESET):
            with self.subTest(row=row):
                self.assert_composer(screen(row), "empty", "")

    def test_dim_suggestion_is_empty(self) -> None:
        row = PROMPT + RESET + DIM + 'Try "edit <filepath> to…"' + RESET
        self.assert_composer(screen(row), "empty", "")

    def test_typed_draft(self) -> None:
        self.assert_composer(screen(PROMPT + "moj szkic zażółć"), "draft", "moj szkic zażółć")

    def test_colour_components_equal_to_2_are_not_dim(self) -> None:
        for colour in ("\x1b[38;2;2;2;2m", "\x1b[48;5;2m"):
            with self.subTest(colour=colour):
                self.assert_composer(screen(PROMPT + colour + "szkic"), "draft", "szkic")

    def test_dim_ends_at_normal_intensity(self) -> None:
        row = PROMPT + DIM + "cień\x1b[22m szkic"
        self.assert_composer(screen(row), "draft", "szkic")

    def test_draft_over_two_lines_is_joined(self) -> None:
        self.assert_composer(screen(PROMPT + "pierwsza", "  druga"), "draft", "pierwsza druga")

    def test_wrapped_doorbell_keeps_its_characters(self) -> None:
        doorbell = "[asystent] message 7f3a waits: run `asystent.py inbox`"
        got = composer.text(screen(PROMPT + doorbell[:30], "  " + doorbell[30:]))
        self.assertEqual("".join(got.split()), "".join(doorbell.split()))

    def test_collapsed_paste_is_a_draft(self) -> None:
        paste = "[Pasted text #1 +3 lines]"
        self.assert_composer(screen(PROMPT + paste), "draft", paste)

    def test_past_prompt_above_an_empty_composer(self) -> None:
        past = RESET + "\x1b[48;2;50;50;50m❯ zrób to" + RESET
        self.assert_composer(screen(PROMPT, above=(past, "")), "empty", "")

    def test_unknown(self) -> None:
        cases = {
            "nothing": "",
            "no rules": PROMPT + "\r\n",
            "one rule": RULE + "\r\n" + PROMPT + "\r\n",
            "short rules": "x" * 60 + "\r\n" + screen(PROMPT).replace("─" * 60, "───"),
            "indented rules": screen(PROMPT).replace(GREY, GREY + " "),
            "shell mode": screen("!\u00a0ls"),
            "past prompt between rules": screen("❯ zrób to"),
            "question dialog": fixture("question-single.ansi"),
            "permission prompt": fixture("permission-bash.ansi"),
        }
        for name, ansi in cases.items():
            with self.subTest(name):
                self.assert_composer(ansi, "unknown", None)


class DialogTest(unittest.TestCase):
    def setUp(self) -> None:
        self.question = fixture("question-single.ansi")
        # The capture splits words with colour codes; edits need them gone.
        self.plain = re.sub(r"\x1b\[[0-9;]*m", "", self.question)

    def edited(self, ansi: str, old: str, new: str) -> str:
        self.assertIn(old, ansi)
        return ansi.replace(old, new)

    def assert_other(self, ansi: str) -> dict:
        dialog = composer.parse_dialog(ansi)
        self.assertEqual((dialog["kind"], dialog["options"]), ("other", []))
        return dialog

    def test_question(self) -> None:
        dialog = composer.parse_dialog(self.question)
        self.assertRegex(dialog.pop("fingerprint"), r"^[0-9a-f]{12}$")
        self.assertEqual(dialog, {
            "kind": "question",
            "header": "Wydruk",
            "question": "Czy trasa ukryta ma być na wydruku?",
            "options": [
                {"key": "1", "label": "Tak, linią przerywaną (Recommended)"},
                {"key": "2", "label": "Nie"},
            ],
        })

    def test_multi_select_and_two_questions_are_other(self) -> None:
        multi = fixture("question-multi.ansi")
        cases = {
            "multi-select": multi,
            "checkboxes under a single-select footer": self.edited(
                re.sub(r"\x1b\[[0-9;]*m", "", multi), "space to toggle", "enter to select"),
            "two questions": fixture("question-two.ansi"),
        }
        for name, ansi in cases.items():
            with self.subTest(name):
                self.assert_other(ansi)

    def test_trust_prompt_is_other(self) -> None:
        dialog = self.assert_other(fixture("trust.ansi"))
        self.assertEqual(dialog["header"], "Trust this folder?")
        self.assertIn("Yes, I trust this folder", dialog["question"])

    def test_permission_prompt_is_other_whatever_the_transcript_says(self) -> None:
        prompt = fixture("permission-bash.ansi")
        above = "Ask · Kolor\r\n  1. tak\r\nenter to select · esc to cancel\r\n"
        for ansi in (prompt, above + prompt):
            dialog = self.assert_other(ansi)
            self.assertEqual(dialog["header"], "Bash command")
            self.assertIn("touch /tmp/", dialog["question"])

    def test_doubtful_question_is_other(self) -> None:
        cases = {
            "no enter to select": ("enter to select", "space to toggle"),
            "not an Ask": ("Ask · Wydruk", "Wydruk"),
            "numbering restarts": ("  Czy trasa", "  1. Czy trasa"),
            "no numbered options": (". ", ") "),
        }
        for name, (old, new) in cases.items():
            with self.subTest(name):
                self.assert_other(self.edited(self.plain, old, new))

    def test_no_dialog(self) -> None:
        for ansi in ("", "\r\n\r\n", screen(PROMPT), screen("!\u00a0ls")):
            with self.subTest(ansi=ansi):
                self.assertIsNone(composer.parse_dialog(ansi))

    def test_fingerprint_follows_content_not_the_marker(self) -> None:
        def fingerprint(ansi: str) -> str:
            return composer.parse_dialog(ansi)["fingerprint"]

        moved = self.edited(self.edited(self.plain, "❯ 1.", "  1."), "  2. Nie", "❯ 2. Nie")
        changed = self.edited(self.plain, "2. Nie", "2. Nigdy")
        self.assertEqual(fingerprint(moved), fingerprint(self.question))
        self.assertNotEqual(fingerprint(changed), fingerprint(self.question))


if __name__ == "__main__":
    unittest.main()
