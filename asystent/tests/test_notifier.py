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

import helpers
from helpers import SCRIPTS, HerdrCase

import herdr_api
import notifier
import role
import store
from herdr_api import HerdrError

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
SETTLED = 2 * notifier.SETTLE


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
    return helpers.agent(pane_id, session, status, **fields)


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class NotifierCase(HerdrCase):
    def setUp(self):
        super().setUp()
        self.root = self.temp_dir()
        # Never the real session bus: a test that needs one starts its own.
        self.patch(mock.patch.dict(os.environ, {
            **self.herdr.env, "ASYSTENT_HOME": str(self.root / "state"),
            "DBUS_SESSION_BUS_ADDRESS": f"unix:path={self.root}/no-bus",
        }))

    def lines(self, name):
        path = self.root / name
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines(True)
                if line.endswith("\n")]

    def until(self, condition):
        # only a failing test waits this long, so it leaves a loaded machine room
        deadline = time.monotonic() + 20
        while not condition():
            if time.monotonic() > deadline:
                self.fail("timed out")
            time.sleep(0.01)


class Desktop:
    """A private bus with `fake_desktop.py` on it, logging to a folder of its own."""

    def __init__(self, ptyxis=True):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "bus.conf").write_text(BUS.format(root=self.root))
        (self.root / "services").mkdir()
        (self.root / "services" / "org.gnome.Ptyxis.service").write_text(
            "[D-BUS Service]\nName=org.gnome.Ptyxis\n"
            f"Exec={shutil.which('touch')} {self.root}/ptyxis-started\n")
        self.processes = []
        self.bus = self.process(["dbus-daemon", f"--config-file={self.root}/bus.conf",
                                 "--nofork", "--print-address"])
        self.address = self.bus.stdout.readline().strip()
        self.server = self.process(
            [notifier.SYSTEM_PYTHON, "-W", "ignore::DeprecationWarning", DESKTOP,
             str(self.root), "ptyxis" if ptyxis else "none"],
            env={**os.environ, "DBUS_SESSION_BUS_ADDRESS": self.address})

    def process(self, args, **options):
        process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   text=True, **options)
        self.processes.append(process)
        return process

    def close(self):
        for process in reversed(self.processes):
            process.kill()
            process.communicate()
        self.tmp.cleanup()


@unittest.skipIf(missing_for_dbus_tests(), missing_for_dbus_tests())
class ChildTest(NotifierCase):
    # started by the test before, so that its start-up is not waited for
    spare: Desktop | None = None

    @classmethod
    def tearDownClass(cls):
        if cls.spare:
            cls.spare.close()
            cls.spare = None

    def desktop(self, ptyxis=True):
        """A desktop of this test's own; its logs are what `lines` reads from here on."""
        if ptyxis:
            found, ChildTest.spare = ChildTest.spare or Desktop(), Desktop()
        else:
            found = Desktop(ptyxis=False)
        self.addCleanup(found.close)
        self.assertEqual(found.server.stdout.readline(), "ready\n")
        self.root, self.bus = found.root, found.bus
        os.environ["DBUS_SESSION_BUS_ADDRESS"] = found.address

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
        found = agent("w1:p1"), agent("w1:p2", session="s2")
        first = self.show(*found, session="s1")
        second = self.show(*found, session="s2")
        self.signal(CLICK, [["ActionInvoked", 8, "default"]])
        self.until(lambda: not alive(first) and not alive(second))
        self.assertEqual(sorted(self.focused()), ["w1:p1", "w1:p2"])
        self.assertEqual(self.closed_by_a_child(), [])

    def test_a_notification_in_its_own_slot_stays_and_still_opens_the_session(self):
        self.desktop()
        notice = self.show(agent("w1:p1"), slot="waiter s1")
        turn = self.show(agent("w1:p1"))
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
                 "notify_child.LIFETIME = 0; notify_child.main(sys.argv[1:])")
        done = subprocess.run([notifier.SYSTEM_PYTHON, "-c", short, SCRIPTS, "s1", "t", "b"],
                              timeout=20)
        self.assertEqual(done.returncode, 0)


class Stop(Exception):
    """The script of a test has run out."""


class WatchTest(NotifierCase):
    """`notifier.run` in this process: herdr's states, its events and the time are the test's."""

    def setUp(self):
        super().setUp()
        self.now, self.listed, self.shown, self.subscribed = 0.0, [], [], []
        self.script, self.refusals = [], 0
        clock = mock.Mock(monotonic=lambda: self.now, sleep=self.pass_time)
        for patcher in (
            mock.patch.object(herdr_api, "agents", lambda: list(self.listed)),
            mock.patch.object(notifier, "Events", self.subscribe),
            mock.patch.object(notifier, "time", clock),
            mock.patch.object(notifier, "can_run", lambda: True),
            mock.patch.object(notifier, "show", self.show),
        ):
            self.patch(patcher)

    def pass_time(self, seconds):
        self.now += seconds

    def show(self, title, body, session):
        if title == "boom":
            raise OSError("cannot fork")
        self.shown.append((title, body))

    def subscribe(self, pane_ids):
        if self.refusals:
            self.refusals -= 1
            raise HerdrError("server_unavailable")
        self.subscribed.append(set(pane_ids))
        return mock.Mock(next=self.next_event)

    def next_event(self, timeout):
        """The next step of the script: agents to be listed, seconds that pass, or a call."""
        if not self.script:
            raise Stop
        step = self.script.pop(0)
        if callable(step):
            step()
        elif isinstance(step, list):
            self.listed = step
        else:
            self.pass_time(min(step, timeout))
            if step > timeout:
                self.script.insert(0, step - timeout)

    def watch(self, found, *steps):
        """What was shown once herdr listed `found` and then everything in `steps` happened."""
        self.listed, self.script = list(found), list(steps)
        with self.assertRaises(Stop):
            notifier.run()
        return self.shown

    def test_blocked_and_done_are_shown_with_the_name_or_terminal_title(self):
        shown = self.watch(
            [agent("w1:p1", "working"), agent("w1:p2", "working", session="s2"),
             agent("w1:p3", "working", session="s3", agent="codex"),
             agent("w1:p4", "working", session="s4")],
            [agent("w1:p1", "blocked", name="Faktury"),
             agent("w1:p2", "done", session="s2", terminal_title_stripped="Testy"),
             agent("w1:p3", "done", session="s3", agent="codex"),
             agent("w1:p4", "idle", session="s4")], SETTLED)
        self.assertEqual(shown, [("Faktury", "Czeka na Ciebie"), ("Testy", "Skończyła turę")])

    def turns(self, status="done", assistant="idle", watcher=None):
        """Who is shown when the assistant, the worker of an open assignment, the one of a
        closed assignment and a session without one all reach `status`."""
        def herd(state, own):
            return [agent("w1:p0", own, session="me", name="assistant"),
                    agent("w1:p1", state, name="worker"),
                    agent("w1:p2", state, session="s2", name="closed"),
                    agent("w1:p3", state, session="s3", name="other")]

        aids = [store.new_assignment("t", "/repo", "w") for _ in range(2)]
        store.update(lambda reg: (
            reg.update(assistant={"session_id": "me"}, watcher=watcher),
            reg["assignments"][aids[0]].update(session_id="s1", pane_id="w1:p1"),
            reg["assignments"][aids[1]].update(session_id="s2", pane_id="w1:p2", state="closed")))
        self.shown.clear()
        shown = self.watch(herd("working", assistant), herd(status, status), SETTLED)
        store.update(lambda reg: reg.update(assignments={}))
        return [title for title, _ in shown]

    def test_a_turns_end_is_shown_where_the_assistant_will_not_pick_it_up(self):
        alive = {"pid": os.getpid(), "beat": store.now()}
        self.assertEqual(self.turns(watcher=alive), ["closed", "other"])
        for case, watcher in {"no waiter": None,
                              "its beat is old": {**alive, "beat": alive["beat"] - 90},
                              "its process is gone": {**alive, "pid": 2 ** 22 + 1}}.items():
            with self.subTest(case):
                self.assertEqual(self.turns(watcher=watcher), ["worker", "closed", "other"])

    def test_while_the_assistant_takes_the_events_up_no_waiter_is_needed(self):
        # the waiter that woke it has left, and the next one starts at the end of that turn
        def herd(state):
            return [agent("w1:p0", "working", session="me"),
                    agent("w1:p1", state, name="worker")]

        aid = store.new_assignment("t", "/repo", "w")
        store.update(lambda reg: (
            reg.update(assistant={"session_id": "me"}),
            reg["assignments"][aid].update(session_id="s1", pane_id="w1:p1")))
        self.assertEqual(self.watch(herd("working"), herd("done"), SETTLED), [])

    def test_a_dialog_is_shown_for_every_session(self):
        self.assertEqual(self.turns("blocked", watcher={"pid": os.getpid(), "beat": store.now()}),
                         ["assistant", "worker", "closed", "other"])

    def test_with_a_register_that_cannot_be_read_every_turns_end_is_shown(self):
        (self.root / "state").mkdir()
        (self.root / "state" / "register.json").write_text("{", encoding="utf-8")
        shown = self.watch([agent("w1:p1", "working", name="a")],
                           [agent("w1:p1", "done", name="a")], SETTLED)
        self.assertEqual(shown, [("a", "Skończyła turę")])

    def test_state_present_at_start_is_not_shown_and_a_state_is_shown_once(self):
        waiting = agent("w1:p1", "blocked")
        done = agent("w1:p2", "done", session="s2", name="b")
        shown = self.watch(
            [waiting, agent("w1:p2", "working", session="s2")],
            [waiting, done], SETTLED, [waiting, done], SETTLED,
            # the pane moved, the session and its state are the same
            [waiting, {**done, "pane_id": "w2:p1"}], SETTLED,
            # missing from a read, as while herdr restores its sessions
            [], SETTLED, [waiting, done], SETTLED)
        self.assertEqual(shown, [("b", "Skończyła turę")])

    def test_session_missing_before_it_was_shown_is_shown_on_return(self):
        blocked = [agent("w1:p1", "blocked", name="a")]
        shown = self.watch([agent("w1:p1", "working", name="a")], blocked, [], blocked, SETTLED)
        self.assertEqual(shown, [("a", "Czeka na Ciebie")])

    def test_a_pane_id_used_again_is_subscribed_again(self):
        first, second = agent("w1:p1"), agent("w1:p2", session="s2")
        self.watch([first, second], [first], [first, second])
        self.assertEqual(self.subscribed, [{"w1:p1", "w1:p2"}] * 2)

    def test_a_notification_that_cannot_be_started_does_not_end_the_notifier(self):
        boom = agent("w1:p1", "done", name="boom")
        other = agent("w1:p2", "working", session="s2", name="a")
        shown = self.watch(
            [agent("w1:p1", "working", name="boom"), other], [boom, other], SETTLED,
            [boom, {**other, "agent_status": "done"}], SETTLED)
        self.assertEqual(shown, [("a", "Skończyła turę")])

    def test_status_that_does_not_last_is_not_shown(self):
        working = [agent("w1:p1", "working", name="a")]
        shown = self.watch(working, [agent("w1:p1", "blocked", name="a")], notifier.SETTLE / 2,
                           working, SETTLED)
        self.assertEqual(shown, [])

    def test_reconnects_after_a_herdr_restart_and_compares_the_state(self):
        def restart():
            self.listed = [agent("w1:p1", "done", name="a"), waiting]
            self.refusals = 2
            raise HerdrError("events_closed")

        waiting = agent("w1:p2", "blocked", session="s2")
        shown = self.watch([agent("w1:p1", "working", name="a"), waiting], restart, SETTLED)
        self.assertEqual(shown, [("a", "Skończyła turę")])
        self.assertEqual((len(self.subscribed), self.refusals), (2, 0))


RUN = """
import sys
sys.path.insert(0, sys.argv[1])
import json
import notifier


def show(*args):
    with open(sys.argv[2], "a", encoding="utf-8") as out:
        out.write(json.dumps(args) + "\\n")


notifier.show, notifier.SYSTEM_PYTHON = show, sys.argv[3]
notifier.SETTLE = 0.1
sys.exit(notifier.run())
"""


class RunTest(NotifierCase):
    """The notifier as a process of its own, on the real socket client."""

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
        # one read to subscribe, one that is the state at the start
        self.until(lambda: len(self.calls("agent", "list")) >= 2)
        return process

    def test_new_pane_is_subscribed(self):
        self.start(agent("w1:p1"))
        self.herdr.set_agents(
            [agent("w1:p1"), agent("w1:p2", "blocked", session="s2", name="new")])
        self.herdr.push_event({"event": "pane.agent_detected", "data": {"pane_id": "w1:p2"}})
        self.until(lambda: self.shown() and len(self.herdr.subscriptions) == 2)
        self.assertIn({"type": "pane.agent_status_changed", "pane_id": "w1:p2"},
                      self.herdr.subscriptions[-1])
        self.assertEqual(self.shown(), [("new", "Czeka na Ciebie")])

    def test_only_one_runs(self):
        self.assertFalse(notifier.running())
        first = self.start()
        self.assertTrue(notifier.running())
        record = json.loads((self.root / "state" / "notifier.lock").read_text(encoding="utf-8"))
        self.assertEqual(record, {"pid": first.pid, "start": role.started(first.pid),
                                  "script": str(Path(SCRIPTS) / "asystent.py"), "version": "0.1.0"})
        second = subprocess.run(self.command(), capture_output=True, timeout=20)
        self.assertEqual(second.returncode, 0)
        self.assertIsNone(first.poll())
        first.kill()
        first.wait()
        self.assertFalse(notifier.running())

    def test_missing_system_python_or_gi(self):
        for python in (str(self.root / "no-python"), shutil.which("false")):
            with self.subTest(python=python):
                done = subprocess.run(self.command(python), capture_output=True,
                                      encoding="utf-8", timeout=20)
                self.assertEqual(done.returncode, 1)
                self.assertEqual(done.stderr, f"error: {python} with gi (python3-gi) not found\n")


# holds the lock as a notifier does, under a command line like one's
HOLD = ("import fcntl, sys, time; lock = open(sys.argv[2], 'a'); "
        "fcntl.flock(lock, fcntl.LOCK_EX); print(flush=True); time.sleep(30)")


class ReplaceTest(NotifierCase):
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
