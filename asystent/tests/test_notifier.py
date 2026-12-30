from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import SCRIPTS, FakeHerdr

import notifier

NOTIFY = r'''
import json, os, sys, time
from pathlib import Path

root = Path(__file__).resolve().parent
config = json.loads((root / "config.json").read_text())
with open(root / "notify.jsonl", "a", encoding="utf-8") as log:
    log.write(json.dumps({"args": sys.argv[1:], "waiter": os.getppid()}) + "\n")
while config["hold"] and not (root / "release").exists():
    time.sleep(0.01)
if config["click"]:
    fd = int(sys.argv[sys.argv.index("--activation-token-fd") + 1])
    os.write(fd, (config["token"] + "\n").encode())
    print("default")
'''

GDBUS = r'''
import json, sys
from pathlib import Path

root = Path(__file__).resolve().parent
with open(root / "gdbus.jsonl", "a", encoding="utf-8") as log:
    log.write(json.dumps(sys.argv[1:]) + "\n")
if "org.freedesktop.DBus.NameHasOwner" in sys.argv:
    print("(%s,)" % ("true" if json.loads((root / "config.json").read_text())["ptyxis"] else "false"))
'''

TOKEN = "gnome-shell/Herdr/4711-3-host_TIME1234567"


def agent(pane_id, status="idle", session="s1", **fields):
    found = {"agent": "claude", "pane_id": pane_id, "agent_status": status, **fields}
    if session:
        found["agent_session"] = {"value": session}
    return found


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class Case(unittest.TestCase):
    def setUp(self):
        self.herdr = FakeHerdr()
        self.addCleanup(self.herdr.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bin = Path(tmp.name)
        for name, code in (("notify-send", NOTIFY), ("gdbus", GDBUS)):
            (self.bin / name).write_text(f"#!{sys.executable} -S\n{code}", encoding="utf-8")
            (self.bin / name).chmod(0o755)
        self.config = {"click": False, "token": TOKEN, "hold": False, "ptyxis": True}
        self.configure()
        # PATH holds only the fakes, so no real notification can ever be shown.
        patcher = mock.patch.dict(os.environ, {
            **self.herdr.env, "PATH": str(self.bin), "ASYSTENT_HOME": str(self.bin / "state"),
        })
        patcher.start()
        self.addCleanup(patcher.stop)

    def configure(self, **changes):
        self.config.update(changes)
        (self.bin / "config.json").write_text(json.dumps(self.config))

    def lines(self, name):
        path = self.bin / name
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
                if line.endswith("}") or line.endswith("]")]

    def shown(self):
        """(title, body) of every notification."""
        return [tuple(call["args"][-2:]) for call in self.lines("notify.jsonl")]

    def activations(self):
        return [call[-1] for call in self.lines("gdbus.jsonl")
                if "org.freedesktop.Application.Activate" in call]

    def focused(self):
        return [call[2] for call in self.herdr.calls() if call[:2] == ["agent", "focus"]]

    def until(self, condition):
        deadline = time.monotonic() + 5
        while not condition():
            if time.monotonic() > deadline:
                self.fail("timed out")
            time.sleep(0.01)


class ClickTest(Case):
    def test_focuses_the_session_in_its_current_pane_and_passes_the_token(self):
        self.herdr.set_agents([agent("w1:p1", session="other"), agent("w2:p7", session="s1")])
        notifier.on_click("s1", TOKEN)
        self.assertEqual(self.focused(), ["w2:p7"])
        self.assertEqual(self.lines("gdbus.jsonl")[-1], [
            "call", "--session", "--dest", "org.gnome.Ptyxis",
            "--object-path", "/org/gnome/Ptyxis",
            "--method", "org.freedesktop.Application.Activate",
            f"{{'activation-token': <'{TOKEN}'>}}"])

    def test_unsafe_token_is_left_out(self):
        self.herdr.set_agents([agent("w1:p1")])
        notifier.on_click("s1", "x'>, 'a': <'y")
        self.assertEqual(self.activations(), ["{}"])

    def test_without_ptyxis_only_the_focus_happens(self):
        self.configure(ptyxis=False)
        self.herdr.set_agents([agent("w1:p1")])
        notifier.on_click("s1", TOKEN)
        self.assertEqual(self.focused(), ["w1:p1"])
        self.assertEqual(self.activations(), [])

    def test_session_that_is_gone_does_nothing(self):
        self.herdr.set_agents([agent("w1:p1", session="other")])
        notifier.on_click("s1", TOKEN)
        self.assertEqual(self.focused(), [])
        self.assertEqual(self.lines("gdbus.jsonl"), [])

    def test_pane_id_stands_for_a_session_without_an_id(self):
        self.herdr.set_agents([agent("w1:p1", session=None)])
        notifier.on_click("w1:p1", TOKEN)
        self.assertEqual(self.focused(), ["w1:p1"])


class ShowTest(Case):
    def show(self, title="t", body="b", session="s1"):
        """Returns the pid of the process that waits for the click, once it is over."""
        notifier.show(title, body, session)
        self.until(lambda: self.lines("notify.jsonl"))
        waiter = self.lines("notify.jsonl")[0]["waiter"]
        self.until(lambda: not alive(waiter))
        return waiter

    def test_returns_at_once_and_a_later_click_is_followed(self):
        self.configure(click=True, hold=True)
        self.addCleanup((self.bin / "release").touch)
        self.herdr.set_agents([agent("w1:p1")])
        notifier.show("t", "b", "s1")
        self.until(lambda: self.lines("notify.jsonl"))
        self.assertEqual(self.focused(), [])
        (self.bin / "release").touch()
        self.until(self.activations)
        self.assertEqual(self.focused(), ["w1:p1"])
        self.assertIn(TOKEN, self.activations()[0])

    def test_text_arrives_as_text(self):
        self.show("-t \"a\" 'b' <c> & d", "-x \"a\" <b> & \\n")
        args = self.lines("notify.jsonl")[0]["args"]
        self.assertEqual(args[:4], ["--app-name", "Herdr", "--action", "default=Otwórz"])
        self.assertEqual(args[-3:], [
            "--", "-t \"a\" 'b' <c> & d", "-x \"a\" &lt;b&gt; &amp; \\\\n"])

    def test_no_click_does_nothing(self):
        self.herdr.set_agents([agent("w1:p1")])
        self.show()
        self.assertEqual(self.herdr.calls(), [])
        self.assertEqual(self.lines("gdbus.jsonl"), [])


RUN = """
import sys
sys.path.insert(0, sys.argv[1])
import notifier
notifier.SETTLE, notifier.RETRY = 0.3, 0.1
sys.exit(notifier.run())
"""


class RunTest(Case):
    def start(self, *found):
        self.herdr.set_agents(list(found))
        process = subprocess.Popen([sys.executable, "-c", RUN, SCRIPTS],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(process.communicate)
        self.addCleanup(process.kill)
        self.compared(2)
        return process

    def reads(self):
        return sum(call[:2] == ["agent", "list"] for call in self.herdr.calls())

    def compared(self, count):
        self.until(lambda: self.reads() >= count)

    def change(self, *found, pane="w1:p1", event="pane.agent_status_changed"):
        """New state plus the event for it; returns once the notifier has read it."""
        before = self.reads()
        self.herdr.set_agents(list(found))
        self.herdr.push_event({"event": event, "data": {"pane_id": pane}})
        self.compared(before + 1)

    def settle(self):
        time.sleep(0.6)

    def test_blocked_and_done_are_shown_with_the_name_or_terminal_title(self):
        self.start(agent("w1:p1", "working"), agent("w1:p2", "working", session="s2"),
                   agent("w1:p3", "working", session="s3", agent="codex"))
        self.change(agent("w1:p1", "blocked", name="Faktury"),
                    agent("w1:p2", "done", session="s2", terminal_title_stripped="Testy"),
                    agent("w1:p3", "done", session="s3", agent="codex"))
        self.until(lambda: len(self.shown()) == 2)
        self.settle()
        self.assertEqual(sorted(self.shown()), [
            ("Faktury", "Czeka na Ciebie"), ("Testy", "Skończyła turę")])

    def test_state_present_at_start_is_not_shown_and_a_state_is_shown_once(self):
        self.start(agent("w1:p1", "blocked"), agent("w1:p2", "working", session="s2"))
        done = agent("w1:p2", "done", session="s2", name="b")
        self.change(agent("w1:p1", "blocked"), done)
        self.until(self.shown)
        self.change(agent("w1:p1", "blocked"), done)
        # the pane moved, the session and its state are the same
        self.change(agent("w1:p1", "blocked"), {**done, "pane_id": "w2:p1"},
                    pane="w2:p1", event="pane.moved")
        self.settle()
        self.assertEqual(self.shown(), [("b", "Skończyła turę")])

    def test_status_that_does_not_last_is_not_shown(self):
        self.start(agent("w1:p1", "working", name="a"))
        self.change(agent("w1:p1", "blocked", name="a"))
        self.change(agent("w1:p1", "working", name="a"))
        self.settle()
        self.assertEqual(self.shown(), [])

    def test_new_pane_is_subscribed(self):
        self.start(agent("w1:p1"))
        self.change(agent("w1:p1"), agent("w1:p2", "blocked", session="s2", name="new"),
                    pane="w1:p2", event="pane.agent_detected")
        self.until(self.shown)
        self.assertIn({"type": "pane.agent_status_changed", "pane_id": "w1:p2"},
                      self.herdr.subscriptions[-1])
        self.assertEqual(self.shown(), [("new", "Czeka na Ciebie")])

    def test_reconnects_after_a_herdr_restart_and_compares_the_state(self):
        self.start(agent("w1:p1", "working", name="a"),
                   agent("w1:p2", "blocked", session="s2"))
        self.herdr.subscribe_error = "server_unavailable"
        self.herdr.set_agents([agent("w1:p1", "done", name="a"),
                               agent("w1:p2", "blocked", session="s2")])
        self.herdr.close_events()
        self.until(lambda: len(self.herdr.subscriptions) >= 3)
        self.herdr.subscribe_error = None
        self.until(self.shown)
        self.settle()
        self.assertEqual(self.shown(), [("a", "Skończyła turę")])

    def test_only_one_runs(self):
        self.assertFalse(notifier.running())
        first = self.start()
        self.assertTrue(notifier.running())
        second = subprocess.run([sys.executable, "-c", RUN, SCRIPTS], capture_output=True,
                                timeout=5)
        self.assertEqual(second.returncode, 0)
        self.assertIsNone(first.poll())
        first.kill()
        first.wait()
        self.assertFalse(notifier.running())

    def test_missing_notify_send(self):
        (self.bin / "notify-send").unlink()
        done = subprocess.run([sys.executable, "-c", RUN, SCRIPTS], capture_output=True,
                              encoding="utf-8", timeout=5)
        self.assertEqual(done.returncode, 1)
        self.assertEqual(done.stderr, "error: notify-send not found\n")


if __name__ == "__main__":
    unittest.main()
