"""herdr calls are answered in-process and the clock moves only when the waiter pauses."""
from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

import helpers
from helpers import Case, HerdrCase, composer_screen

import deliver
import herdr_api
import notifier
import role
import store
import view
import waiter

T0 = 1_000_000.0
EMPTY = composer_screen()
DRAFT = composer_screen("mój szkic")
CLAUDE, SHELL, DEAD = 100, 200, 999999


def agent(pane="w1:p1", session="s1", status="working", seq=1, **fields):
    return helpers.agent(pane, session, status, state_change_seq=seq,
                         **{"focused": False, **fields})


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


def asked(*places, since=T0 - 15, seq=1):
    """`sessions` of a register that has seen these at a dialog since then."""
    return {place: {"seq": seq, "epoch": 0, "stopped": None, "blocked": since}
            for place in places}


def missing(session="s1", since=T0 - 10, episode=50):
    return {"A1": {"session": session, "server": None, "since": since, "episode": episode}}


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
        for found_ in blocked:
            reg.setdefault("sessions", {}).update(asked(
                waiter._place(found_), seq=found_["state_change_seq"]))
        conditions = waiter.conditions(reg, blocked, T0)
        self.assertEqual(
            [(c["kind"], c["aid"], c["pane"], c["key"]) for c in conditions],
            [("pane_blocked", "A1", "w1:p1", "blocked:s1@w1:p1:0:7"),
             ("pane_blocked", None, "w1:p2", "blocked:stranger@w1:p2:0:2"),
             ("pane_blocked", None, "w1:p3", "blocked:@w1:p3:0:3")])

    def test_a_dialog_is_reported_once_it_has_stood_longer_where_the_owner_is(self):
        for focused, stands in ((False, 15), (True, 120)):
            with self.subTest(focused=focused):
                reg = register(assignment(), sessions=asked("s1@w1:p1", since=T0, seq=7))
                shown = [agent(status="blocked", seq=7, focused=focused)]
                self.assertEqual(kinds(reg, shown, T0 + stands - 1), [])
                self.assertEqual(kinds(reg, shown, T0 + stands), ["pane_blocked"])
                # another dialog than the one seen: its own time has not begun
                self.assertEqual(kinds(reg, [{**shown[0], "state_change_seq": 9}], T0 + 999), [])

    def test_a_session_that_left_its_open_assignment(self):
        reg = register(assignment(), missing=missing())
        gone = "gone:A1:s1:50"
        self.assertEqual(found(reg, []), [("pane_closed", "A1", gone)])
        self.assertEqual(found(reg, [agent(session="new")]), [("changed", "A1", gone)])
        self.assertEqual(found(reg, [agent(pane="w9:p9")]), [])  # moved, not gone

    def test_a_session_is_gone_only_after_being_missed_ten_seconds_apart(self):
        for record in ({}, missing(since=T0 - 9), missing(session="earlier")):
            with self.subTest(record):
                self.assertEqual(found(register(assignment(), missing=record), []), [])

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
                                 [("quiet", "A1", "quiet:A1:4:s1@w1:p1:0:3")])
                self.assertEqual(found(reg, [agent(status=status)], T0 - 1), [])
        self.assertEqual(kinds(reg, [agent(status="working")], T0 + 9999), [])
        silent = register(assignment(age=600))
        self.assertEqual(found(silent, [agent(status="idle")]), [("quiet", "A1", "quiet:A1:0:s1@w1:p1:0:1")])

    def test_quiet_counts_from_when_the_session_was_seen_to_stop(self):
        reg = register(assignment(report="progress", age=9999),
                       sessions={"s1@w1:p1": {"seq": 2, "epoch": 1, "stopped": T0 - 599}})
        self.assertEqual(kinds(reg, [agent(status="idle", seq=2)]), [])
        self.assertEqual(found(reg, [agent(status="idle", seq=2)], T0 + 1),
                         [("quiet", "A1", "quiet:A1:4:s1@w1:p1:1:2")])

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

    def test_a_report_explains_nothing_that_was_typed_after_it(self):
        idle = [agent(status="idle")]
        for report in ("blocked", "paused", "done", "failed"):
            for state in ("sending", "sent", "received"):
                with self.subTest(report=report, state=state):
                    typed = {"n": 1, "kind": "message", "state": state,
                             "queued_at": T0 - 600, "typed_at": T0 - 600}
                    reg = register(assignment(report=report, age=700, messages=[typed]))
                    self.assertIn("quiet", kinds(reg, idle))
                    self.assertNotIn("quiet", kinds(reg, idle, T0 - 1))
        # a later delivery starts a new quiet period, even if the status never changed
        self.assertEqual(found(reg, idle), [("quiet", "A1", "quiet:A1:4:s1@w1:p1:0:1:999400")])
        # claimed and put back: nothing reached the session
        typed["state"] = "queued"
        reg = register(assignment(report="blocked", age=700, messages=[typed]))
        self.assertNotIn("quiet", kinds(reg, idle))

    def test_nothing_is_said_about_a_pane_whose_claude_has_no_session_id_yet(self):
        reg = register(assignment(), missing=missing())
        self.assertEqual(found(reg, [agent(session=None)]), [])

    def test_a_pause_is_checked_every_full_hour(self):
        reg = register(assignment(state="waiting", report="paused", age=3599))
        self.assertEqual(found(reg, [agent()]), [])
        self.assertEqual(found(reg, [agent()], T0 + 1), [("pause_check", "A1", "pause:4:1")])
        self.assertEqual(found(reg, [agent()], T0 + 3601), [("pause_check", "A1", "pause:4:2")])

    def test_an_overdue_message_is_reported_once_per_message(self):
        queued = {"n": 2, "kind": "message", "state": "queued", "queued_at": T0 - 901}
        reg = register(assignment(messages=[queued]),
                       assignment(state="closed", messages=[queued]))
        self.assertEqual(found(reg, [agent()]), [("undelivered", "A1", "undelivered:A1:2:queued")])

    def test_without_an_answer_from_herdr_only_the_register_is_judged(self):
        queued = {"n": 1, "kind": "message", "state": "queued", "queued_at": T0 - 901}
        reg = register(assignment(report="paused", age=3600, messages=[queued]),
                       assignment(report="progress", age=9999), missing=missing())
        self.assertEqual(kinds(reg, None), ["pause_check", "undelivered"])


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


class ClaudePidTest(Case):
    def setUp(self):
        self.proc = self.temp_dir()
        self.patch(mock.patch.object(role, "PROC", self.proc))

    def process(self, pid, name, parent):
        (self.proc / str(pid)).mkdir()
        (self.proc / str(pid) / "stat").write_text(f"{pid} ({name}) S {parent} 1 1 0\n")

    def test_the_nearest_ancestor_named_claude(self):
        self.process(os.getpid(), "python3", SHELL)
        self.process(SHELL, "sh) (odd", CLAUDE)
        self.process(CLAUDE, "claude", 50)
        self.process(50, "claude", 1)
        self.assertEqual(role.claude_pid(), CLAUDE)

    def test_none_without_such_an_ancestor(self):
        self.process(os.getpid(), "claude", SHELL)
        self.process(SHELL, "sh", 0)
        self.assertIsNone(role.claude_pid())


class WaitCase(HerdrCase):
    def setUp(self):
        super().setUp()
        tmp = self.temp_dir()
        self.proc = tmp / "proc"
        for pid, name, parent in ((os.getpid(), "python3", SHELL), (SHELL, "sh", CLAUDE),
                                  (CLAUDE, "claude", 1)):
            (self.proc / str(pid)).mkdir(parents=True)
            (self.proc / str(pid) / "stat").write_text(f"{pid} ({name}) S {parent} 1\n")
        self.clock = T0
        self.agents, self.screens, self.typed, self.script = [], {}, [], []
        self.notified = []
        self.real_pause = waiter.pause
        for patcher in (
            mock.patch.dict(os.environ, {**self.herdr.env, "ASYSTENT_HOME": str(tmp / "state")}),
            mock.patch.object(store, "now", lambda: self.clock),
            mock.patch.object(role, "PROC", self.proc),
            mock.patch.object(waiter, "pause", self.pause),
            mock.patch.object(notifier, "show", lambda *args: self.notified.append(args)),
            mock.patch.object(deliver, "sleep", lambda seconds: None),
            mock.patch.object(herdr_api, "agents", lambda: list(self.agents)),
            mock.patch.object(herdr_api, "screen", lambda pane: self.screens[pane]),
            mock.patch.object(herdr_api, "prompt", self.prompt),
        ):
            self.patch(patcher)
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
        self.assertIn("from the plugin's Stop hook, also in the middle of a turn", header)
        self.assertIn("`asystent show <aid>`", header)
        self.assertTrue(header.endswith(view.DATA_NOTE), header)
        self.assertEqual(line, "#1 A1 session docs question: Który format?")
        self.assertEqual(store.unacked()[0]["woken_at"], self.clock)
        self.assertIsNone(self.watcher())

    def test_the_wake_marks_a_done_from_before_the_queued_message(self):
        self.agents = [agent(status="working")]
        aid = self.new()
        store.approve(aid, "tak", "to")
        store.add_message(aid, "approval", "x")
        store.add_event(aid, "done", "gotowe")
        _, text = self.wait()
        self.assertIn("#1 A1 session docs done (reported before message 1 was acknowledged: "
                      "about earlier work): gotowe", text)

    def test_a_waiter_whose_record_is_cleared_leaves_without_waking(self):
        self.agents = [agent()]
        aid = self.new()

        def cleared():
            store.update(lambda reg: reg.update(watcher=None))
            store.add_event(aid, "question", "?")

        self.at(5, cleared)
        self.assertEqual(self.wait(), (0, ""))
        self.assertIsNone(store.unacked()[0]["woken_at"])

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
        self.assertTrue(18 <= self.clock - T0 <= 20, self.clock - T0)
        self.assertIn("#1 pane w1:p1 pane_blocked: stranger", text)

    def test_events_left_behind_are_reported_in_order_and_not_in_a_loop(self):
        self.agents = [agent(status="blocked")]
        aid = self.new()
        store.add_event(aid, "question", "pierwsze")
        store.add_event(aid, "done", "drugie")
        store.update(lambda reg: reg.update(
            watcher={"pid": DEAD, "session_id": "me", "beat": self.clock, "token": "old"}))
        # a worker's own report does not wait for the dialog to stand
        lines = self.wait()[1].splitlines()[1:]
        self.assertEqual(([line.split()[0] for line in lines], self.clock - T0), (["#1", "#2"], 0))
        self.assertIn("#3 A1 session docs pane_blocked", self.wait()[1])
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


class DialogTimeTest(WaitCase):
    def show(self, seq=2, status="blocked", focused=False):
        self.agents = [agent(status=status, seq=seq, focused=focused)]
        self.push()

    def test_a_dialog_answered_before_it_has_stood_wakes_nobody(self):
        self.agents = [agent()]
        self.new()
        self.at(3, self.show)
        self.at(12, lambda: self.show(3, "working"))
        self.assertIn("renew", self.wait(max_s=200)[1])
        self.assertEqual(store.unacked(), [])

    def test_a_dialog_replaced_by_another_starts_its_own_time(self):
        self.agents = [agent()]
        self.new()
        self.at(3, self.show)
        self.at(13, lambda: self.show(4))
        self.assertIn(" pane_blocked: ", self.wait()[1])
        self.assertTrue(28 <= self.clock - T0 <= 30, self.clock - T0)

    def test_the_dialog_the_owner_is_at_waits_two_minutes_or_until_they_leave_it(self):
        for left, expected in ((None, 123), (40, 40)):
            with self.subTest(left=left):
                self.clock = T0
                store.update(lambda reg: reg.update(sessions={}, assignments={}))
                (store.state_dir() / "events.jsonl").unlink(missing_ok=True)
                store.update(lambda reg: reg.update(applied=0, acked=[], woken={}))
                self.agents = [agent()]
                self.new()
                self.at(3, lambda: self.show(focused=True))
                if left:
                    self.at(left, lambda: self.show(focused=False))
                self.assertIn(" pane_blocked: ", self.wait(max_s=500)[1])
                self.assertTrue(expected <= self.clock - T0 <= expected + 2, self.clock - T0)


class GrowthTest(WaitCase):
    def test_an_idle_tick_reads_neither_the_register_nor_the_log(self):
        self.agents = [agent()]
        store.add_event(self.new(), "progress", "testy")
        read = []

        def counted(real):
            def call(path, *args, **kwargs):
                read.append(path.name)
                return real(path, *args, **kwargs)
            return call

        with mock.patch.object(Path, "read_text", counted(Path.read_text)), \
                mock.patch.object(Path, "read_bytes", counted(Path.read_bytes)):
            self.wait(max_s=100)
        # one tick a second: the register is read only for what is due, the log not at all
        self.assertLess(read.count("register.json"), 40)
        self.assertLess(read.count("events.jsonl"), 3)

    def logged(self):
        return [line.split()[1].rstrip(",") for line in
                (store.state_dir() / "events.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_old_handled_events_leave_the_log_and_a_standing_dialog_is_not_told_again(self):
        self.agents = [agent(status="blocked")]
        aid = self.new()
        self.assertIn("pane_blocked", self.wait()[1])
        store.add_event(aid, "progress", "stare")
        store.ack(2)
        self.clock += 8 * 86400
        self.assertIn("renew", self.wait(max_s=30)[1])
        self.assertEqual(self.logged(), ["1"])  # its condition still holds
        self.agents = [agent(seq=3)]
        self.clock += 3600
        self.assertIn("renew", self.wait(max_s=30)[1])
        self.assertEqual(self.logged(), [])

    def test_what_is_known_of_a_pane_long_gone_is_forgotten(self):
        def known():
            self.wait(max_s=1)
            return sorted(store.load()["sessions"])

        self.agents = [agent(), agent("w1:p2", "s2")]
        both = known()
        self.agents = [agent()]
        self.assertEqual(known(), both)
        self.clock += 6 * 86400
        self.assertEqual(known(), both)
        self.clock += 2 * 86400
        self.assertEqual(known(), ["s1@w1:p1"])


class OccurrenceTest(WaitCase):
    def handled(self, **wait):
        """Wakes, acknowledges, and returns the lines of the wake."""
        lines = self.wait(**wait)[1].splitlines()[1:]
        if lines:
            store.ack(store.unacked()[-1]["seq"])
        return lines

    def restart(self):
        """A new herdr server creates its socket anew."""
        os.utime(self.herdr.socket_path, ns=(1, 1))

    def blocked(self):
        self.agents = [agent(status="blocked", seq=3)]

    def test_a_new_block_after_herdr_numbers_from_the_start_again(self):
        self.blocked()
        self.assertEqual(len(self.handled()), 1)
        self.agents = [agent(seq=1)]
        self.assertEqual(self.handled(max_s=30), [])
        self.blocked()
        self.assertEqual(len(self.handled()), 1)

    def test_a_restart_that_no_waiter_saw_a_lower_number_after(self):
        self.blocked()
        self.handled()
        self.restart()
        self.assertEqual(len(self.handled()), 1)
        self.assertEqual(self.handled(max_s=30), [])

    def test_one_session_in_two_panes_is_reported_once_per_real_occurrence(self):
        first = agent("w1:p1", status="blocked", seq=10)
        self.agents = [first, agent("w1:p2", seq=2)]
        self.assertEqual(len(self.handled()), 1)
        for second in (5, 10, 15):
            self.at(second, self.push)
        self.assertEqual(self.handled(max_s=30), [])
        self.agents = [first, agent("w1:p2", status="blocked", seq=3)]
        self.assertEqual(len(self.handled()), 1)  # the other pane's own dialog
        self.assertEqual(self.handled(max_s=30), [])

    def test_a_session_stopped_in_two_panes_goes_quiet_once_and_after_ten_minutes(self):
        store.add_event(self.new(), "progress", "testy")
        self.clock += 3600
        self.agents = [agent("w1:p1", status="idle", seq=2), agent("w1:p2", status="idle", seq=10)]
        for second in range(3650, 4300, 50):
            self.at(second, self.push)
        self.assertIn(" quiet: ", self.handled(max_s=900)[0])
        self.assertAlmostEqual(self.clock - T0, 4200, delta=3)
        self.assertEqual(self.handled(max_s=60), [])

    def test_a_missing_session_is_looked_for_again_ten_seconds_later(self):
        self.new()
        self.agents = [agent()]

        def leave():
            self.agents = []
            self.push("pane_closed")

        self.at(3, leave)
        self.assertIn(" pane_closed: ", self.handled()[0])
        self.assertTrue(13 <= self.clock - T0 <= 15, self.clock - T0)

    def test_a_session_listed_late_is_not_closed(self):
        self.new()
        self.at(5, lambda: setattr(self, "agents", [agent()]))
        self.at(5, lambda: self.push("pane.agent_detected"))
        self.assertEqual(self.handled(max_s=40), [])

    def test_a_restarted_herdr_gets_its_ten_seconds_again(self):
        self.new()
        self.assertEqual(self.handled(max_s=5), [])  # missed once
        self.clock += 100
        self.restart()
        self.at(110, lambda: setattr(self, "agents", [agent()]))
        self.at(110, lambda: self.push("pane.agent_detected"))
        self.assertEqual(self.handled(max_s=40), [])

    def test_each_time_a_session_leaves_is_reported_once(self):
        self.new()
        self.assertEqual(len(self.handled()), 1)
        self.restart()
        self.assertEqual(self.handled(max_s=30), [])  # the same absence
        self.agents = [agent()]
        self.assertEqual(self.handled(max_s=1), [])
        self.agents = []
        self.assertEqual(len(self.handled()), 1)


class HerdrDownTest(WaitCase):
    def setUp(self):
        super().setUp()
        self.down = True
        self.patch(mock.patch.object(herdr_api, "agents", self.listing))

    def listing(self):
        if self.down:
            raise herdr_api.HerdrError("timeout")
        return list(self.agents)

    def test_two_minutes_without_herdr_wake_and_notify_then_hourly(self):
        code, text = self.wait(max_s=1000)
        self.assertEqual(code, 2)
        self.assertIn("error: herdr has not answered for 2 minutes (timeout)", text)
        self.assertTrue(120 <= self.clock - T0 <= 135, self.clock - T0)
        self.assertEqual([args[2] for args in self.notified], ["me"])
        self.assertIn("herdr still does not answer", self.wait(max_s=30)[1])
        self.assertEqual(len(self.notified), 1)
        self.clock += 3600
        self.assertIn("error: herdr has not answered", self.wait()[1])
        self.assertEqual(len(self.notified), 2)

    def test_a_short_absence_is_forgotten(self):
        self.at(100, lambda: setattr(self, "down", False))
        self.assertNotIn("herdr", self.wait(max_s=200)[1])
        self.assertEqual(self.notified, [])
        self.assertIsNone(store.load()["herdr_down"])

    def test_a_message_overdue_for_a_second_reason_is_reported_again(self):
        self.down = False
        self.agents = [agent()]
        aid = self.new()
        store.add_message(aid, "message", "x")
        with mock.patch.object(deliver, "flush", lambda aid: "held:draft"):
            self.clock += 901
            self.assertIn("is not typed yet", self.wait(max_s=30)[1])
            store.ack(1)
            store.set_message(aid, 1, state="sending", typed_at=self.clock)
            self.clock += 901
            self.assertIn("may not have been submitted", self.wait(max_s=30)[1])

    def test_messages_still_fall_overdue(self):
        store.add_message(self.new(), "message", "x")
        self.clock += 901
        self.assertIn(" undelivered: ", self.wait(max_s=30)[1])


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
        store.update(lambda reg: reg.update(assistant=None))
        self.assertEqual(self.wait(), (0, ""))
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

    def test_one_failing_delivery_stops_neither_the_others_nor_the_wake(self):
        def flush(aid):
            if aid == "A1":
                raise OSError("no lock")
            self.typed.append((self.clock - T0, aid))
            return "sent"

        for _ in range(2):
            store.add_message(self.new(), "message", "x")
        self.agents = [agent()]
        with mock.patch.object(deliver, "flush", flush):
            text = self.wait()[1]
        self.assertIn("A1 session docs undelivered: message 1 (message) could not be "
                      "delivered: OSError: no lock", text)
        # one event for one reason: the overdue message's key is the same
        self.assertEqual(store.unacked()[0]["key"], "undelivered:A1:1:queued")
        self.assertEqual(self.typed, [(0, "A2")])

    def test_reports_wake_before_any_delivery_is_tried(self):
        self.queue(EMPTY)
        store.add_event("A1", "done", "gotowe")
        self.assertIn(" done: ", self.wait()[1])
        self.assertEqual(self.typed, [])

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
        self.assertLessEqual(self.clock - T0, 62 + 60 + waiter.DIALOG_S)

    def test_state_is_read_every_fifteen_seconds_while_herdr_refuses_the_socket(self):
        self.agents = [agent()]
        self.herdr.subscribe_error = "unavailable"
        self.at(20, lambda: setattr(self, "agents", [agent(status="blocked", seq=2)]))
        self.assertIn("pane_blocked", self.wait()[1])
        self.assertLessEqual(self.clock - T0, 20 + waiter.POLL_S + waiter.DIALOG_S + 1)


class FailureTest(WaitCase):
    def failing(self, error=KeyError("boom\nnow")):
        return mock.patch.object(herdr_api, "agents", side_effect=error)

    def test_the_wake_says_what_failed_and_where(self):
        with self.failing():
            code, text = self.wait()
        self.assertEqual(code, 2)
        self.assertEqual(text.splitlines(), [text])
        self.assertIn("error: ", text)
        self.assertIn("KeyError: 'boom", text)
        self.assertIn(str(store.state_dir()), text)
        self.assertIn("Traceback", (store.state_dir() / "waiter.log").read_text(encoding="utf-8"))
        self.assertEqual([args[2:] for args in self.notified], [("me", "waiter me")])
        self.assertIsNone(self.watcher())

    def test_a_repeat_is_sat_out_and_wakes_five_minutes_after_the_last(self):
        watched = []
        with self.failing():
            self.wait()
            self.at(100, lambda: watched.append(waiter.alive(store.load(), self.clock)))
            self.assertEqual(self.wait()[0], 2)
        self.assertEqual(self.clock - T0, 300)
        self.assertEqual(watched, [False])
        self.assertEqual(len(self.notified), 1)

    def test_after_sitting_it_out_the_waiter_watches_again(self):
        with self.failing():
            self.wait()
        self.agents = [agent()]
        beats = []
        with mock.patch.object(herdr_api, "agents", side_effect=[KeyError("boom\nnow")]
                               + [self.agents] * 100):
            self.at(320, lambda: beats.append(waiter.alive(store.load(), self.clock)))
            self.assertIn("renew", self.wait(max_s=350)[1])
        self.assertEqual(beats, [True])

    def test_another_failure_is_told_at_once(self):
        with self.failing():
            self.wait()
        with self.failing(ValueError("other")):
            self.assertIn("ValueError", self.wait()[1])
        self.assertEqual((self.clock - T0, len(self.notified)), (0, 2))

    def test_a_random_temporary_name_does_not_make_a_failure_new(self):
        for name in ("/s/.tmp-ab12", "/s/.tmp-cd34"):
            with self.failing(OSError(28, "No space left on device", name)):
                self.assertEqual(self.wait()[0], 2)
        self.assertEqual((self.clock - T0, len(self.notified)), (300, 1))

    def unrecordable(self):
        store.update(lambda reg: None)
        (store.state_dir() / "waiter-error").mkdir()

    def test_two_waiters_failing_together_give_one_notification_and_one_wake(self):
        other = []

        def meanwhile(*args):
            self.notified.append(args)
            if len(self.notified) == 1:
                other.append(self.wait())

        with self.failing(), mock.patch.object(notifier, "show", meanwhile):
            self.assertEqual(self.wait()[0], 2)
        self.assertEqual((other, len(self.notified)), ([(0, "")], 1))

    def only_one_sits_out(self):
        """A second waiter fails while the first one waits to wake."""
        other = []
        self.at(10, lambda: other.append(self.wait()))
        self.assertEqual(self.wait()[0], 2)
        self.assertEqual((other, len(self.notified), self.clock - T0), ([(0, "")], 1, 300))

    def test_only_one_waiter_sits_out_a_repeat(self):
        with self.failing():
            self.wait()
            self.only_one_sits_out()

    def test_only_one_waiter_sits_out_a_failure_that_cannot_be_recorded(self):
        self.unrecordable()
        with self.failing():
            self.only_one_sits_out()

    def test_a_state_directory_that_cannot_be_opened_still_ends_in_one_late_wake(self):
        self.unrecordable()
        real = os.open

        def refuse(path, *args, **kwargs):
            if path == store.state_dir():
                raise PermissionError(13, "denied")
            return real(path, *args, **kwargs)

        with self.failing(), mock.patch.object(os, "open", refuse):
            self.assertEqual(self.wait()[0], 2)
        self.assertEqual(self.clock - T0, 300)

    def test_an_orphan_sitting_out_a_failure_leaves(self):
        with self.failing():
            self.wait()
            self.at(10, lambda: (self.proc / str(CLAUDE) / "stat").unlink())
            self.assertEqual(self.wait(), (0, ""))
        self.assertLessEqual(self.clock - T0, 11)

    def test_a_record_that_cannot_be_removed_does_not_swallow_the_wake(self):
        real = store.mark_woken

        def then_the_disk_fills(*args):
            real(*args)
            broken = mock.patch.object(store, "update", side_effect=OSError(28, "full"))
            broken.start()
            self.addCleanup(broken.stop)

        store.add_event(self.new(), "done", "gotowe")
        self.agents = [agent()]
        with mock.patch.object(store, "mark_woken", then_the_disk_fills):
            self.assertIn(" done: gotowe", self.wait()[1])


if __name__ == "__main__":
    unittest.main()
