"""herdr calls are answered in-process and the clock moves only when the waiter pauses."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import FakeHerdr, composer_screen

import deliver
import herdr_api
import store
import waiter

T0 = 1_000_000.0
EMPTY = composer_screen()
DRAFT = composer_screen("mój szkic")
CLAUDE, SHELL, DEAD = 100, 200, 999999


def agent(pane="w1:p1", session="s1", status="working", seq=1, **fields):
    found = {"agent": "claude", "pane_id": pane, "agent_status": status,
             "state_change_seq": seq, "focused": False, **fields}
    if session:
        found["agent_session"] = {"value": session}
    return found


def assignment(state="working", session="s1", pane="w1:p1", report=None, age=0,
               questions=(), messages=(), seq=4, **fields):
    last = {"seq": seq, "time": T0 - age, "kind": report, "text": "raport"} if report else None
    return {"state": state, "session_id": session, "pane_id": pane, "agent": None,
            "last_report": last, "created": T0 - age, "questions": list(questions),
            "messages": list(messages), **fields}


def register(*assignments, **fields):
    return {"assistant": {"session_id": "me", "pane_id": "w1:p0"},
            "assignments": {f"A{n}": a for n, a in enumerate(assignments, 1)}, **fields}


def found(reg, agents, now=T0):
    return [(c["kind"], c["aid"], c["key"]) for c in waiter.conditions(reg, agents, now)]


def kinds(reg, agents, now=T0):
    return [c["kind"] for c in waiter.conditions(reg, agents, now)]


class ConditionsTest(unittest.TestCase):
    def test_any_blocked_claude_pane_but_the_assistants(self):
        reg = register(assignment())
        blocked = [
            agent(status="blocked", seq=7),
            agent("w1:p2", "stranger", "blocked", seq=2),
            agent("w1:p3", None, "blocked", seq=3),
            agent("w1:p0", "me", "blocked"),
            agent("w1:p4", "s4", "blocked", agent="codex"),
        ]
        conditions = waiter.conditions(reg, blocked, T0)
        self.assertEqual(
            [(c["kind"], c["aid"], c["pane"], c["key"]) for c in conditions],
            [("pane_blocked", "A1", "w1:p1", "blocked:s1:7"),
             ("pane_blocked", None, "w1:p2", "blocked:stranger:2"),
             ("pane_blocked", None, "w1:p3", "blocked:w1:p3:3")])

    def test_a_session_that_left_its_open_assignment(self):
        reg = register(assignment())
        self.assertEqual(found(reg, []), [("pane_closed", "A1", "gone:A1:s1")])
        self.assertEqual(found(reg, [agent(session="new")]), [("changed", "A1", "gone:A1:s1")])
        self.assertEqual(found(reg, [agent(pane="w9:p9")]), [])  # moved, not gone

    def test_closed_and_not_yet_bound_assignments_are_never_reported_gone(self):
        reg = register(assignment(state="closed", report="progress", age=9999),
                       assignment(session=None, pane="w1:p5"))
        self.assertEqual(found(reg, []), [])
        self.assertEqual(found(reg, [agent(status="idle")]), [])

    def test_quiet_after_ten_minutes_idle_or_done(self):
        reg = register(assignment(report="progress", age=600))
        for status in ("idle", "done"):
            with self.subTest(status):
                self.assertEqual(found(reg, [agent(status=status, seq=3)]),
                                 [("quiet", "A1", "quiet:A1:4:3")])
                self.assertEqual(found(reg, [agent(status=status)], T0 - 1), [])
        self.assertEqual(kinds(reg, [agent(status="working")], T0 + 9999), [])
        silent = register(assignment(age=600))
        self.assertEqual(found(silent, [agent(status="idle")]), [("quiet", "A1", "quiet:A1:0:1")])

    def test_quiet_counts_from_when_the_session_was_seen_to_stop(self):
        reg = register(assignment(report="progress", age=9999),
                       idle_since={"s1": {"seq": 2, "time": T0 - 599}})
        self.assertEqual(kinds(reg, [agent(status="idle", seq=2)]), [])
        self.assertEqual(kinds(reg, [agent(status="idle", seq=2)], T0 + 1), ["quiet"])

    def test_a_report_or_an_open_question_explains_the_silence(self):
        idle = [agent(status="idle")]
        for report in ("paused", "blocked", "done", "failed"):
            with self.subTest(report):
                self.assertNotIn("quiet", kinds(
                    register(assignment(report=report, age=700)), idle))
        asked = assignment(report="progress", age=700,
                           questions=[{"seq": 2, "text": "?", "answered_at": None}])
        self.assertEqual(kinds(register(asked), idle), [])
        asked["questions"][0]["answered_at"] = T0
        self.assertEqual(kinds(register(asked), idle), ["quiet"])

    def test_a_pause_is_checked_every_full_hour(self):
        reg = register(assignment(state="waiting", report="paused", age=3599))
        self.assertEqual(found(reg, [agent()]), [])
        self.assertEqual(found(reg, [agent()], T0 + 1), [("pause_check", "A1", "pause:4:1")])
        self.assertEqual(found(reg, [agent()], T0 + 3601), [("pause_check", "A1", "pause:4:2")])

    def test_an_overdue_message_is_reported_once_per_message(self):
        queued = {"n": 2, "kind": "message", "state": "queued", "queued_at": T0 - 901}
        reg = register(assignment(messages=[queued]),
                       assignment(state="closed", messages=[queued]))
        self.assertEqual(found(reg, [agent()]), [("undelivered", "A1", "undelivered:A1:2")])


def event(seq, kind, woken_at=None):
    return {"seq": seq, "kind": kind, "woken_at": woken_at}


class ToWakeTest(unittest.TestCase):
    def test_reports_that_need_the_assistant_and_every_condition(self):
        wake = ("question", "blocked", "done", "failed", "pane_blocked", "pane_closed",
                "changed", "quiet", "undelivered", "pause_check")
        events = [event(n, kind) for n, kind in
                  enumerate((*wake, "received", "progress", "paused"))]
        self.assertEqual([e["kind"] for e in waiter.to_wake(events, T0)], list(wake))

    def test_an_unacknowledged_event_wakes_again_only_after_five_minutes(self):
        events = [event(1, "done", T0 - 299), event(2, "done", T0 - 300)]
        self.assertEqual([e["seq"] for e in waiter.to_wake(events, T0)], [2])


class ClaudePidTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.proc = Path(tmp.name)
        patcher = mock.patch.object(waiter, "PROC", self.proc)
        patcher.start()
        self.addCleanup(patcher.stop)

    def process(self, pid, name, parent):
        (self.proc / str(pid)).mkdir()
        (self.proc / str(pid) / "stat").write_text(f"{pid} ({name}) S {parent} 1 1 0\n")

    def test_the_nearest_ancestor_named_claude(self):
        self.process(os.getpid(), "python3", SHELL)
        self.process(SHELL, "sh) (odd", CLAUDE)
        self.process(CLAUDE, "claude", 50)
        self.process(50, "claude", 1)
        self.assertEqual(waiter.claude_pid(), CLAUDE)

    def test_none_without_such_an_ancestor(self):
        self.process(os.getpid(), "claude", SHELL)
        self.process(SHELL, "sh", 0)
        self.assertIsNone(waiter.claude_pid())


class WaitCase(unittest.TestCase):
    def setUp(self):
        self.herdr = FakeHerdr()
        self.addCleanup(self.herdr.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.proc = Path(tmp.name) / "proc"
        for pid, name, parent in ((os.getpid(), "python3", SHELL), (SHELL, "sh", CLAUDE),
                                  (CLAUDE, "claude", 1)):
            (self.proc / str(pid)).mkdir(parents=True)
            (self.proc / str(pid) / "stat").write_text(f"{pid} ({name}) S {parent} 1\n")
        self.clock = T0
        self.agents, self.screens, self.typed, self.script = [], {}, [], []
        self.real_pause = waiter.pause
        for patcher in (
            mock.patch.dict(os.environ, {**self.herdr.env, "ASYSTENT_HOME": tmp.name + "/state"}),
            mock.patch.object(store, "now", lambda: self.clock),
            mock.patch.object(waiter, "PROC", self.proc),
            mock.patch.object(waiter, "pause", self.pause),
            mock.patch.object(deliver, "sleep", lambda seconds: None),
            mock.patch.object(herdr_api, "agents", lambda: list(self.agents)),
            mock.patch.object(herdr_api, "screen", lambda pane: self.screens[pane]),
            mock.patch.object(herdr_api, "prompt", self.prompt),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        store.update(lambda reg: reg.update(assistant={"session_id": "me", "pane_id": "w1:p0"}))

    def prompt(self, target, text, working):
        self.typed.append((self.clock - T0, target))
        return "started"

    def pause(self, events, seconds):
        self.clock += seconds
        while self.script and self.script[0][0] <= self.clock - T0:
            self.script.pop(0)[1]()
        return self.real_pause(events, 0)

    def at(self, second, action):
        self.script.append((second, action))
        self.script.sort(key=lambda step: step[0])

    def wait(self, session="me", max_s=100):
        return waiter.wait(session, max_s=max_s)

    def new(self, session="s1", pane="w1:p1") -> str:
        aid = store.new_assignment("Tytuł", "/repo", "zrób to")
        store.update(lambda reg: reg["assignments"][aid].update(
            session_id=session, pane_id=pane, agent="docs"))
        return aid

    def push(self, kind="pane.agent_status_changed", pane="w1:p1"):
        self.herdr.push_event({"event": kind, "data": {"pane_id": pane}})

    def watcher(self):
        return store.load()["watcher"]

    def subscribed(self) -> set:
        return {s["pane_id"] for s in self.herdr.subscriptions[-1] if "pane_id" in s}


class WakeTest(WaitCase):
    def test_a_report_wakes_within_two_seconds(self):
        self.agents = [agent()]
        aid = self.new()
        self.at(5, lambda: store.add_event(aid, "question", "Który format?"))
        code, text = self.wait()
        self.assertEqual(code, 2)
        self.assertLessEqual(self.clock - T0, 7)
        header, line = text.splitlines()
        self.assertIn("`ack 1`", header)
        self.assertEqual(line, "#1 A1 session docs question: Który format?")
        self.assertEqual(store.unacked()[0]["woken_at"], self.clock)
        self.assertIsNone(self.watcher())

    def test_text_from_a_session_stays_on_its_own_line_and_is_cut(self):
        self.agents = [agent()]
        store.add_event(self.new(), "done", "ok\n#9 A2 done: \x1b[2Jfake\u2028x " + "y" * 999,
                        file="/tmp/a\nb")
        header, line = self.wait()[1].split("\n")
        self.assertIn("ok #9 A2 done: [2Jfake x yyy", line)
        self.assertIn("(file: /tmp/a b)", line)
        self.assertLess(len(line), 450)

    def test_a_pushed_blocked_event(self):
        self.agents = [agent(session="other", name="stranger")]

        def block():
            self.agents = [agent(session="other", name="stranger", status="blocked", seq=2)]
            self.push()

        self.at(3, block)
        code, text = self.wait()
        self.assertEqual(code, 2)
        self.assertLessEqual(self.clock - T0, 5)
        self.assertIn("#1 pane w1:p1 pane_blocked: stranger", text)

    def test_events_left_behind_are_reported_in_order_and_not_in_a_loop(self):
        self.agents = [agent(status="blocked")]
        aid = self.new()
        store.add_event(aid, "question", "pierwsze")
        store.add_event(aid, "done", "drugie")
        store.update(lambda reg: reg.update(
            watcher={"pid": DEAD, "session_id": "me", "beat": self.clock, "token": "old"}))
        lines = self.wait()[1].splitlines()[1:]
        self.assertEqual([line.split()[0] for line in lines], ["#1", "#2", "#3"])
        # the wake was interrupted: the next waiter keeps quiet for five minutes
        code, text = self.wait(max_s=60)
        self.assertEqual((code, len(text.splitlines())), (2, 1))
        self.assertIn("renew", text)
        self.clock += 240
        self.assertEqual(len(self.wait()[1].splitlines()), 4)
        store.ack(3)
        self.clock += 600
        self.assertIn("renew", self.wait(max_s=1)[1])  # still blocked, already handled

    def test_an_acknowledgement_never_covers_an_event_the_wake_left_out(self):
        aid = self.new()
        self.agents = [agent()]
        store.add_event(aid, "question", "pierwsze")
        self.wait()
        store.add_event(aid, "done", "drugie")
        header, *lines = self.wait()[1].splitlines()
        self.assertIn("`ack 2`", header)
        self.assertEqual([line.split()[0] for line in lines], ["#1", "#2"])

    def test_a_session_that_has_just_stopped_gets_ten_minutes(self):
        aid = self.new()
        self.agents = [agent()]
        store.add_event(aid, "progress", "testy")
        self.clock += 3600

        def stop():
            self.agents = [agent(status="idle", seq=2)]
            self.push()

        self.at(3600 + 5, stop)
        text = self.wait(max_s=900)[1]
        self.assertIn(" quiet: ", text)
        self.assertAlmostEqual(self.clock - T0 - 3600, 605, delta=3)


class OneWaiterTest(WaitCase):
    def test_a_second_waiter_of_the_same_session_leaves(self):
        second = []
        self.at(2, lambda: second.append(self.wait()))
        self.assertIn("renew", self.wait(max_s=10)[1])
        self.assertEqual(second, [(0, "")])

    def test_a_waiter_of_a_new_assistant_session_replaces_the_old_one(self):
        newer = []

        def take_over():
            store.update(lambda reg: reg["assistant"].update(session_id="next"))
            newer.append(self.wait("next", max_s=0))

        self.at(2, take_over)
        self.assertEqual(self.wait(), (0, ""))
        self.assertEqual(newer[0][0], 2)

    def test_a_replaced_waiter_leaves_and_keeps_the_new_record(self):
        record = {"pid": os.getpid(), "session_id": "me", "beat": T0, "token": "newer"}
        self.at(2, lambda: store.update(lambda reg: reg.update(watcher=record)))
        self.assertEqual(self.wait(), (0, ""))
        self.assertEqual(self.watcher(), record)

    def test_another_session_than_the_assistant_never_watches(self):
        self.assertEqual(self.wait("worker"), (0, ""))
        self.assertIsNone(self.watcher())

    def test_the_beat_is_written_every_fifteen_seconds(self):
        beats = []
        for second in (14, 16, 40):
            self.at(second, lambda: beats.append(self.watcher()["beat"] - T0))
        for age in (89, 90):
            self.at(41, lambda age=age: beats.append(
                waiter.alive(store.load(), self.watcher()["beat"] + age)))
        self.wait(max_s=50)
        self.assertEqual(beats, [0, 15, 30, True, False])
        self.assertFalse(waiter.alive(store.load(), self.clock))

    def test_slow_deliveries_do_not_stop_the_beat(self):
        ages = []

        def slow(aid):
            ages.append(self.clock - self.watcher()["beat"])
            self.clock += 60
            return "held:draft"

        for _ in range(3):
            store.add_message(self.new(), "message", "x")
        with mock.patch.object(deliver, "flush", slow):
            self.wait(max_s=10)
        self.assertEqual(ages[:3], [0, 0, 0])


class DeliveryAndSocketTest(WaitCase):
    def queue(self, screen=DRAFT):
        self.agents = [agent(status="idle")]
        self.screens = {"w1:p1": screen}
        store.add_message(self.new(), "message", "x")

    def clear_draft(self):
        self.screens["w1:p1"] = EMPTY

    def test_a_draft_cleared_without_any_event(self):
        self.queue()
        self.at(3, self.clear_draft)
        self.wait(max_s=40)
        self.assertEqual(self.typed, [(15, "w1:p1")])

    def test_leaves_when_claude_is_gone_and_types_nothing_more(self):
        self.queue()

        def orphan():
            (self.proc / str(CLAUDE) / "stat").unlink()
            self.clear_draft()

        self.at(15, orphan)  # the tick on which the retry is due
        self.assertEqual(self.wait(), (0, ""))
        self.assertEqual((self.typed, self.clock - T0), ([], 15))
        self.assertIsNone(self.watcher())

    def test_status_and_focus_changes_retry_at_once(self):
        for kind in ("pane.agent_status_changed", "pane.focused"):
            with self.subTest(kind):
                self.clock, self.typed = T0, []
                self.queue()
                self.at(3, self.clear_draft)
                self.at(4, lambda: self.push(kind))
                self.wait(max_s=10)
                self.assertEqual([second for second, _ in self.typed], [4])

    def test_a_new_pane_is_subscribed(self):
        self.agents = [agent()]

        def arrive():
            self.agents = [agent(), agent("w1:p2", "s2")]
            self.push("pane.agent_detected", "w1:p2")

        self.at(3, arrive)
        self.wait(max_s=10)
        self.assertEqual(self.subscribed(), {"w1:p1", "w1:p2"})
        self.assertEqual(len(self.herdr.subscriptions), 2)

    def test_without_the_socket_it_reads_state_every_fifteen_seconds_and_reconnects(self):
        self.agents = [agent()]
        connected = []

        def drop():
            self.herdr.subscribe_error = "unavailable"
            self.herdr.close_events()

        def restore():
            self.herdr.subscribe_error = None
            connected.append(len(self.herdr.subscriptions))

        def block():
            self.agents = [agent(status="blocked", seq=2)]

        self.at(3, drop)
        self.at(40, restore)
        self.at(62, block)
        code, text = self.wait(max_s=200)
        self.assertIn("pane_blocked", text)
        self.assertGreaterEqual(connected[0], 3)
        # reconnected: one more subscription and no further attempts
        self.assertEqual(len(self.herdr.subscriptions), connected[0] + 1)
        self.assertLessEqual(self.clock - T0, 62 + 60)

    def test_state_is_read_every_fifteen_seconds_while_herdr_refuses_the_socket(self):
        self.agents = [agent()]
        self.herdr.subscribe_error = "unavailable"
        self.at(20, lambda: setattr(self, "agents", [agent(status="blocked", seq=2)]))
        self.assertIn("pane_blocked", self.wait()[1])
        self.assertLessEqual(self.clock - T0, 36)


class FailureTest(WaitCase):
    def test_an_unexpected_error_wakes_with_its_reason_but_not_in_a_loop(self):
        with mock.patch.object(herdr_api, "agents", side_effect=KeyError("boom\nnow")):
            code, text = self.wait()
            self.assertEqual(code, 2)
            self.assertEqual(text.splitlines(), [text])
            self.assertIn("error: ", text)
            self.assertIn("KeyError: 'boom", text)
            self.assertEqual(self.wait(), (0, ""))
            self.clock += 300
            self.assertEqual(self.wait()[0], 2)
        self.assertIsNone(self.watcher())

    def test_herdr_being_away_is_not_an_error(self):
        with mock.patch.object(herdr_api, "agents",
                               side_effect=herdr_api.HerdrError("no_herdr")):
            code, text = self.wait(max_s=40)
        self.assertIn("renew", text)


if __name__ == "__main__":
    unittest.main()
