from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import SCRIPTS, FakeHerdr

import notifier
import role

# No standard service directories, so nothing installed here can be started by the tests.
BUS = """<busconfig>
<type>session</type>
<listen>unix:dir={root}</listen>
<servicedir>{root}/services</servicedir>
<policy context="default">
<allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/>
</policy>
</busconfig>
"""

DESKTOP = str(Path(__file__).resolve().parent / "fake_desktop.py")
TOKEN = "gnome-shell/Herdr/4711-3-host_TIME1234567"
CLICK = [["ActivationToken", 7, TOKEN], ["ActionInvoked", 7, "default"]]
CLOSED = [["NotificationClosed", 7, 2]]


def missing_for_dbus_tests():
    if not shutil.which("dbus-daemon"):
        return "dbus-daemon is not installed"
    try:
        found = subprocess.run([notifier.SYSTEM_PYTHON, "-c", "from gi.repository import Gio"],
                               capture_output=True)
    except OSError:
        return f"{notifier.SYSTEM_PYTHON} is not there"
    return f"{notifier.SYSTEM_PYTHON} has no gi" if found.returncode else None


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
        self.root = Path(tmp.name)
        # Never the real session bus: a test that needs one starts its own.
        patcher = mock.patch.dict(os.environ, {
            **self.herdr.env, "ASYSTENT_HOME": str(self.root / "state"),
            "DBUS_SESSION_BUS_ADDRESS": f"unix:path={self.root}/no-bus",
        })
        patcher.start()
        self.addCleanup(patcher.stop)

    def lines(self, name):
        path = self.root / name
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines(True)
                if line.endswith("\n")]

    def until(self, condition):
        deadline = time.monotonic() + 5
        while not condition():
            if time.monotonic() > deadline:
                self.fail("timed out")
            time.sleep(0.01)


@unittest.skipIf(missing_for_dbus_tests(), missing_for_dbus_tests())
class ChildTest(Case):
    def desktop(self, ptyxis=True):
        (self.root / "bus.conf").write_text(BUS.format(root=self.root))
        (self.root / "services").mkdir()
        (self.root / "services" / "org.gnome.Ptyxis.service").write_text(
            "[D-BUS Service]\nName=org.gnome.Ptyxis\n"
            f"Exec={shutil.which('touch')} {self.root}/ptyxis-started\n")
        self.bus = self.process(["dbus-daemon", f"--config-file={self.root}/bus.conf",
                                 "--nofork", "--print-address"])
        os.environ["DBUS_SESSION_BUS_ADDRESS"] = self.bus.stdout.readline().strip()
        server = self.process([notifier.SYSTEM_PYTHON, "-W", "ignore::DeprecationWarning",
                               DESKTOP, str(self.root),
                               "ptyxis" if ptyxis else "none"])
        self.assertEqual(server.stdout.readline(), "ready\n")

    def process(self, args):
        process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   text=True)
        self.addCleanup(process.communicate)
        self.addCleanup(process.kill)
        return process

    def show(self, *found, session="s1", title="t", body="b", **options):
        """Returns the pid of the child once its notification is up."""
        before = len(self.lines("notified.jsonl"))
        self.herdr.set_agents(list(found))
        notifier.show(title, body, session, **options)
        self.until(lambda: len(self.lines("notified.jsonl")) > before)
        self.child = self.lines("notified.jsonl")[before]["pid"]
        return self.child

    def closed_by_a_child(self):
        return self.lines("closed.jsonl")

    def signal(self, *commands):
        partial = self.root / "commands.tmp"
        partial.write_text(json.dumps([c for group in commands for c in group]))
        partial.replace(self.root / "commands")

    def ended(self):
        self.until(lambda: not alive(self.child))

    def focused(self):
        return [call[2] for call in self.herdr.calls() if call[:2] == ["agent", "focus"]]

    def test_click_focuses_the_session_in_its_current_pane_and_passes_the_token(self):
        self.desktop()
        self.show(agent("w1:p1", session="other"), agent("w2:p7"))
        self.assertTrue(alive(self.child))
        self.assertEqual(self.focused(), [])
        self.herdr.set_agents([agent("w1:p1", session="other"), agent("w3:p1")])
        self.signal(CLICK)
        self.ended()
        self.assertEqual(self.focused(), ["w3:p1"])
        self.assertEqual(self.lines("activated.jsonl"), [{"activation-token": TOKEN}])

    def test_a_new_notification_replaces_the_one_of_its_session(self):
        self.desktop()
        first = self.show()
        # The old child cannot react yet; the new notification must not depend on it.
        os.kill(first, signal.SIGSTOP)
        self.addCleanup(lambda: alive(first) and os.kill(first, signal.SIGCONT))
        second = self.show()
        os.kill(first, signal.SIGCONT)
        self.until(lambda: not alive(first))
        self.assertEqual(self.closed_by_a_child(), [7])
        self.assertTrue(alive(second))

    def test_each_session_keeps_its_own_notification(self):
        self.desktop()
        first = self.show(session="s1")
        second = self.show(session="s2")
        time.sleep(0.3)
        self.assertTrue(alive(first) and alive(second))
        self.assertEqual(self.closed_by_a_child(), [])

    def test_a_notification_in_its_own_slot_stays_and_still_opens_the_session(self):
        self.desktop()
        notice = self.show(agent("w1:p1"), slot="waiter s1")
        turn = self.show(agent("w1:p1"))
        time.sleep(0.3)
        self.assertTrue(alive(notice) and alive(turn))
        self.signal(CLICK, [["ActionInvoked", 8, "default"]])  # 7 is the notice, 8 the turn's
        self.until(lambda: not alive(notice) and not alive(turn))
        self.assertEqual(self.focused(), ["w1:p1", "w1:p1"])

    def test_text_arrives_as_text_with_the_action(self):
        self.desktop()
        self.show(title="-t \"a\" 'b' <c> & d", body="-x \"a\" <b> & \\n")
        sent = self.lines("notified.jsonl")[0]
        self.assertEqual(
            (sent["app"], sent["title"], sent["body"], sent["actions"]),
            ("Herdr", "-t \"a\" 'b' <c> & d", "-x \"a\" &lt;b&gt; &amp; \\n",
             ["default", "Otwórz"]))

    def test_click_reported_just_after_the_close_is_followed(self):
        self.desktop()
        self.show(agent("w1:p1"))
        self.signal(CLOSED)
        time.sleep(0.2)
        self.signal([["ActionInvoked", 7, "default"]])
        self.ended()
        self.assertEqual(self.focused(), ["w1:p1"])
        self.assertEqual(self.lines("activated.jsonl"), [{}])

    def test_dismissed_notification_or_a_click_on_another_one_does_nothing(self):
        self.desktop()
        self.show(agent("w1:p1"))
        self.signal([["ActionInvoked", 8, "default"], ["NotificationClosed", 8, 2]], CLOSED)
        self.ended()
        self.assertEqual(self.herdr.calls(), [])
        self.assertEqual(self.lines("activated.jsonl"), [])

    def test_session_that_is_gone_does_nothing(self):
        self.desktop()
        self.show(agent("w1:p1", session="other"))
        self.signal(CLICK)
        self.ended()
        self.assertEqual(self.focused(), [])
        self.assertEqual(self.lines("activated.jsonl"), [])

    def test_pane_id_stands_for_a_session_without_an_id(self):
        self.desktop()
        self.show(agent("w1:p1", session=None), session="w1:p1")
        self.signal(CLICK)
        self.ended()
        self.assertEqual(self.focused(), ["w1:p1"])

    def test_without_ptyxis_only_the_focus_happens(self):
        self.desktop(ptyxis=False)
        self.show(agent("w1:p1"))
        self.signal(CLICK)
        self.ended()
        self.assertEqual(self.focused(), ["w1:p1"])
        self.assertFalse((self.root / "ptyxis-started").exists())

    def test_ends_when_the_bus_is_gone(self):
        self.desktop()
        self.show()
        self.bus.kill()
        self.ended()

    def test_ends_when_nothing_happens_for_its_lifetime(self):
        self.desktop()
        short = ("import sys; sys.path.insert(0, sys.argv.pop(1)); import notify_child; "
                 "notify_child.LIFETIME = 1; notify_child.main(sys.argv[1:])")
        done = subprocess.run([notifier.SYSTEM_PYTHON, "-c", short, SCRIPTS, "s1", "t", "b"],
                              timeout=5)
        self.assertEqual(done.returncode, 0)


RUN = """
import sys
sys.path.insert(0, sys.argv[1])
import json
import notifier
import role


def show(*args):
    if args[0] == "boom":
        raise OSError("cannot fork")
    with open(sys.argv[2], "a", encoding="utf-8") as out:
        out.write(json.dumps(args) + "\\n")


notifier.show, notifier.SYSTEM_PYTHON = show, sys.argv[3]
notifier.SETTLE, notifier.RETRY = 0.3, 0.1
sys.exit(notifier.run())
"""


class RunTest(Case):
    def command(self, python=None):
        # `true` passes the start check for gi, which these tests do not need.
        return [sys.executable, "-c", RUN, SCRIPTS, str(self.root / "shown.jsonl"),
                python or shutil.which("true")]

    def shown(self):
        """(title, body) of every notification."""
        return [tuple(args[:2]) for args in self.lines("shown.jsonl")]

    def start(self, *found):
        self.herdr.set_agents(list(found))
        process = subprocess.Popen(self.command(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True)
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
                   agent("w1:p3", "working", session="s3", agent="codex"),
                   agent("w1:p4", "working", session="s4"))
        self.change(agent("w1:p1", "blocked", name="Faktury"),
                    agent("w1:p2", "done", session="s2", terminal_title_stripped="Testy"),
                    agent("w1:p3", "done", session="s3", agent="codex"),
                    agent("w1:p4", "idle", session="s4"))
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
        self.settle()  # the moved pane has its own subscription by now
        # missing from a read, as while herdr restores its sessions
        self.change()
        self.change(agent("w1:p1", "blocked"), done)
        self.settle()
        self.assertEqual(self.shown(), [("b", "Skończyła turę")])

    def test_session_missing_before_it_was_shown_is_shown_on_return(self):
        self.start(agent("w1:p1", "working", name="a"))
        self.change(agent("w1:p1", "blocked", name="a"))
        self.change()
        self.change(agent("w1:p1", "blocked", name="a"))
        self.until(self.shown)

    def test_a_pane_id_used_again_is_subscribed_again(self):
        first, second = agent("w1:p1"), agent("w1:p2", session="s2")
        self.start(first, second)
        self.change(first, pane="w1:p2", event="pane.closed")
        self.change(first, second, pane="w1:p2", event="pane.agent_detected")
        self.until(lambda: len(self.herdr.subscriptions) == 2)
        self.assertIn({"type": "pane.agent_status_changed", "pane_id": "w1:p2"},
                      self.herdr.subscriptions[-1])

    def test_a_notification_that_cannot_be_started_does_not_end_the_notifier(self):
        process = self.start(agent("w1:p1", "working", name="boom"),
                             agent("w1:p2", "working", session="s2", name="a"))
        boom = agent("w1:p1", "done", name="boom")
        self.change(boom, agent("w1:p2", "working", session="s2", name="a"))
        self.settle()
        self.change(boom, agent("w1:p2", "done", session="s2", name="a"))
        self.until(self.shown)
        self.assertIsNone(process.poll())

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
        record = json.loads((self.root / "state" / "notifier.lock").read_text(encoding="utf-8"))
        self.assertEqual(record, {"pid": first.pid, "start": role.started(first.pid),
                                  "script": str(Path(SCRIPTS) / "asystent.py"), "version": "0.1.0"})
        second = subprocess.run(self.command(), capture_output=True, timeout=5)
        self.assertEqual(second.returncode, 0)
        self.assertIsNone(first.poll())
        first.kill()
        first.wait()
        self.assertFalse(notifier.running())

    def test_missing_system_python_or_gi(self):
        for python in (str(self.root / "no-python"), shutil.which("false")):
            with self.subTest(python=python):
                done = subprocess.run(self.command(python), capture_output=True,
                                      encoding="utf-8", timeout=5)
                self.assertEqual(done.returncode, 1)
                self.assertEqual(done.stderr, f"error: {python} with gi (python3-gi) not found\n")


# holds the lock as a notifier does, under a command line like one's
HOLD = ("import fcntl, sys, time; lock = open(sys.argv[2], 'a'); "
        "fcntl.flock(lock, fcntl.LOCK_EX); print(flush=True); time.sleep(30)")


class ReplaceTest(Case):
    def setUp(self):
        super().setUp()
        (self.root / "state").mkdir()
        self.lock = self.root / "state" / "notifier.lock"
        self.script = str(Path(SCRIPTS) / "asystent.py")
        self.spawned = []

    def holder(self, script=None, argv=None, record=None, **fields):
        script = script or self.script
        process = subprocess.Popen(
            [sys.executable, "-c", HOLD, *(argv or [script, str(self.lock), "notifier"])],
            stdout=subprocess.PIPE, text=True)
        self.addCleanup(process.communicate)
        self.addCleanup(process.kill)
        process.stdout.readline()  # it has the lock
        self.lock.write_text(record or json.dumps({
            "pid": process.pid, "start": role.started(process.pid), "script": script,
            "version": "0.1.0", **fields}), encoding="utf-8")
        return process

    def replaced(self, process) -> bool:
        """Whether `start` ended the holder; it starts a new one then, and only then."""
        self.spawned.clear()
        spawn = mock.Mock(Popen=lambda argv, **_: self.spawned.append(argv) or mock.Mock(),
                          DEVNULL=subprocess.DEVNULL)
        with mock.patch.object(notifier, "subprocess", spawn):
            notifier.start()
        ended = process.poll() is not None
        process.kill()
        process.wait()
        expected = [[sys.executable, str(notifier.SCRIPT), "notifier"]] if ended else []
        self.assertEqual(self.spawned, expected)
        return ended

    def test_the_one_from_this_folder_and_version_stays(self):
        self.assertFalse(self.replaced(self.holder()))

    def test_one_from_another_folder_or_version_or_with_its_files_gone_is_replaced(self):
        old = str(self.root / "0.0.9" / "scripts" / "asystent.py")
        with self.subTest("another folder"):
            self.assertTrue(self.replaced(self.holder(old)))
        with self.subTest("another version"):
            self.assertTrue(self.replaced(self.holder(version="0.0.9")))
        with self.subTest("files gone"), mock.patch.object(notifier, "SCRIPT", Path(old)):
            self.assertTrue(self.replaced(self.holder(old)))

    def test_nothing_is_ended_that_is_not_proven_to_be_a_notifier(self):
        other = {"version": "0.0.9"}
        for case, how in {
            "started at another time": {"start": 1, **other},
            "not a notifier's command line":
                {"argv": [self.script, str(self.lock), "serve"], **other},
            "a record from before": {"record": "123\n"},
        }.items():
            with self.subTest(case):
                self.assertFalse(self.replaced(self.holder(**how)))


if __name__ == "__main__":
    unittest.main()
