from __future__ import annotations

import itertools
import os
import subprocess
import sys
import unittest
from functools import partial
from unittest import mock

import helpers
from helpers import RULE, SCRIPTS, HerdrCase, composer_screen as screen

import deliver
import herdr_api
import store

EMPTY = screen()
DRAFT = screen("mój szkic")
CUT = (" [Cut: the missing part may limit this approval. Read the whole file before doing "
       "anything under it.]")
DIALOG = "\n".join([RULE, " Do you want to proceed?", " ❯ 1. Yes", "   2. No"]) + "\n"


agent = partial(helpers.agent, name="docs", focused=False)


class DeliverCase(HerdrCase):
    def setUp(self):
        super().setUp()
        self.patch(mock.patch.dict(
            os.environ, {**self.herdr.env, "ASYSTENT_HOME": str(self.temp_dir())}))
        self.patch(self.herdr.in_process())
        self.clock = 1_000_000.0
        self.patch(mock.patch.object(store, "now", lambda: self.clock))
        self.pauses = []
        self.patch(mock.patch.object(deliver, "sleep", self.pauses.append))
        self.herdr.set_agents([agent()])
        self.herdr.set_screen("w1:p1", EMPTY)

    def new(self, session="s1", pane_id="w1:p1", name="docs", use_tech_lead=False) -> str:
        aid = store.new_assignment("Tytuł", "/repo", "zrób to", use_tech_lead)
        store.update(lambda reg: reg["assignments"][aid].update(
            session_id=session, pane_id=pane_id, agent=name))
        return aid

    def queued(self, kind="message", **assignment) -> str:
        aid = self.new(**assignment)
        store.add_message(aid, kind, "treść")
        return aid

    def states(self, aid="A1") -> list:
        return [m["state"] for m in store.messages(aid)]

    def line(self, aid="A1", n=1) -> str:
        return deliver.doorbell(aid, store.messages(aid)[n - 1], self.assignment(aid))

    def typed(self) -> list:
        """The calls that put something into a pane."""
        return [c for c in self.herdr.calls() if c[:2] in (["agent", "prompt"], ["agent", "send-keys"])]

    def keys(self) -> list:
        return [c[2:] for c in self.typed() if c[1] == "send-keys"]


class DoorbellTest(DeliverCase):
    def build(self, kind, words="Tak, rób.", covers="wymagania 1-3", use_tech_lead=False):
        aid = self.new(use_tech_lead=use_tech_lead)
        store.approve(aid, words, covers)
        message = store.add_message(aid, kind, "treść")
        return deliver.doorbell(aid, message, self.assignment(aid)), message["path"]

    def date(self) -> str:
        return self.assignment()["approvals"][0]["date"]

    def test_message(self):
        line, path = self.build("message")
        self.assertEqual(line, f"[asystent A1/1] Read {path} and act on it.")

    def test_adoption(self):
        line, path = self.build("adoption")
        self.assertEqual(line, f"[asystent A1/1] Read {path}. It only asks how you report; "
                               "your current work and permissions stay as they are.")

    def test_brief(self):
        line, path = self.build("brief")
        self.assertEqual(
            line, f"[asystent A1/1] Read {path} and carry it out. Owner's approval, relayed by "
                  f'the assistant: "Tak, rób." ({self.date()}, covers: wymagania 1-3).')

    def test_brief_for_tech_lead(self):
        line, path = self.build("brief", use_tech_lead=True)
        self.assertTrue(line.startswith(f"/tech-lead:run --auto [asystent A1/1] Read {path} and "),
                        line)

    def test_each_message_quotes_the_approval_it_was_queued_under(self):
        aid = self.new()
        store.approve(aid, "Rób.", "wymagania")
        store.add_message(aid, "brief", "treść")
        store.approve(aid, "Wydawaj.", "wydanie")
        message = store.add_message(aid, "approval", "treść")
        self.assertIn(f'"Rób." ({self.date()}, covers: wymagania).', self.line(n=1))
        self.assertEqual(
            self.line(n=2),
            f"[asystent A1/2] Read {message['path']}. Owner's approval, relayed by the assistant: "
            f'"Wydawaj." ({self.date()}, covers: wydanie).')

    def test_the_typed_approval_is_one_line_of_visible_characters_inside_its_quotes(self):
        words = 'tak\r\nrób\n\nto\u2028\x03\tte\u200braz "już"\u202e'
        line, _ = self.build("approval", words=words, covers='a\n"b\u2066"')
        self.assertTrue(line.endswith(
            f""": "tak rób to teraz 'już'" ({self.date()}, covers: a 'b')."""), line)
        self.assertEqual(line.splitlines(), [line])

    def test_quotes_are_whole_while_the_line_has_room_for_them(self):
        for case, words, covers in (("long words", "y" * 400, "wymagania"),
                                    ("long covers", "tak", "z" * 400)):
            with self.subTest(case=case):
                line, _ = self.build("approval", words=words, covers=covers)
                self.assertIn(f'"{words}" (', line)
                self.assertTrue(line.endswith(f"covers: {covers})."), line)

    def test_cut_quotes_say_that_the_rest_may_limit_the_approval(self):
        """Claude Code 2.1.358 shows a paste above 800 UTF-16 units as `[Pasted text #N]`."""
        two_units = "\U0001F600" * 2000
        for case, words, covers, whole in (
                ("both long", "x" * 2000, "z" * 2000, ()),
                ("long covers only", "tak", "z" * 2000, ('"tak" (',)),
                ("long words only", "x" * 2000, "bez druku", ("covers: bez druku)",)),
                ("characters of two units", two_units, two_units, ())):
            with self.subTest(case=case):
                line, path = self.build("brief", words=words, covers=covers, use_tech_lead=True)
                units = len(line.encode("utf-16-le")) // 2
                self.assertTrue(690 <= units <= 700, f"{units}: {line}")
                self.assertTrue(line.endswith(CUT), line)
                self.assertIn(path, line)
                self.assertIn("…", line)
                for part in whole:
                    self.assertIn(part, line)

    def test_a_long_state_directory_leaves_the_quotes_less_room_but_keeps_the_note(self):
        for case, folder, limit in (("200 characters", "d" * 200, 700),
                                    ("past the limit by itself", "/".join(["d" * 200] * 4), None)):
            with self.subTest(case=case), mock.patch.dict(
                    os.environ, {"ASYSTENT_HOME": f"{os.environ['ASYSTENT_HOME']}/{folder}"}):
                line, path = self.build("brief", words="x" * 2000, covers="z" * 2000)
                self.assertTrue(line.endswith(CUT), line)
                self.assertIn(path, line)
                if limit:
                    self.assertLessEqual(len(line), limit)

    def test_a_message_without_its_approval_copy_is_never_typed(self):
        aid = self.new()
        store.approve(aid, "tak", "wymagania")
        store.add_message(aid, "brief", "treść")
        store.update(lambda reg: reg["assignments"][aid]["messages"][0].pop("approval"))
        with self.assertRaises(store.StoreError):
            deliver.flush(aid)
        self.assertEqual((self.typed(), self.states()), ([], ["queued"]))


# `deliver.flush` whose first pause between the composer reads lasts until `argv[4]` processes
# have asked for a typing lock, so they are sure to overlap there
FLUSH = """
import fcntl, sys, time, types
sys.path.insert(0, sys.argv[1])
import deliver
asked, everyone = sys.argv[3], int(sys.argv[4])


def flock(*args):
    with open(asked, "a") as out:
        out.write("x")
    fcntl.flock(*args)


def pause(_):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        with open(asked, "a+") as seen:
            seen.seek(0)
            if len(seen.read()) >= everyone:
                return
        time.sleep(0.01)


deliver.fcntl = types.SimpleNamespace(flock=flock, LOCK_EX=fcntl.LOCK_EX)
deliver.sleep = pause
print(deliver.flush(sys.argv[2]))
"""


class FlushTest(DeliverCase):
    def test_an_empty_composer_read_twice_gets_the_doorbell(self):
        aid = self.queued()
        self.assertEqual(deliver.flush(aid), "sent")
        self.assertEqual(self.typed(), [["agent", "prompt", "w1:p1", self.line(), "--wait",
                                         "--until", "working", "--until", "blocked",
                                         "--timeout", "8000"]])
        reads = [c for c in self.herdr.calls() if c[:2] == ["pane", "read"]]
        self.assertEqual((len(reads), self.pauses), (3, [0.3]))
        self.assertEqual(self.states(), ["sent"])

    def test_a_working_session_queues_the_text_itself(self):
        self.herdr.set_agents([agent(status="working")])
        self.assertEqual(deliver.flush(self.queued()), "sent")
        self.assertEqual(self.typed(), [["agent", "prompt", "w1:p1", self.line()]])

    def test_nothing_queued_asks_herdr_nothing(self):
        aid = self.new()
        self.assertEqual(deliver.flush(aid), "nothing")
        self.assertEqual(self.herdr.calls(), [])
        with self.assertRaises(store.StoreError):
            deliver.flush("A9")

    def test_held_messages_stay_queued_and_nothing_is_typed(self):
        cases = {
            "blocked": ("blocked", agent(status="blocked"), EMPTY),
            "status unknown": ("unknown", agent(status="unknown"), EMPTY),
            "draft": ("draft", agent(), DRAFT),
            "dialog on screen": ("unknown", agent(), DIALOG),
            "focused": ("focused", agent(focused=True), EMPTY),
            "pane gone": ("gone", agent(pane_id="w1:p2", session="s2"), EMPTY),
            "another session in the pane": ("changed", agent(session="s2"), EMPTY),
        }
        aid = self.queued()
        for case, (reason, found, shown) in cases.items():
            with self.subTest(case=case):
                self.herdr.set_agents([found])
                self.herdr.set_screen("w1:p1", shown)
                self.assertEqual(deliver.flush(aid), f"held:{reason}")
                self.assertEqual((self.typed(), self.states()), ([], ["queued"]))

    def test_no_session_id_yet(self):
        self.herdr.set_agents([agent(session=None)])
        self.assertEqual(deliver.flush(self.queued(session=None)), "held:gone")
        self.assertEqual((self.typed(), self.states()), ([], ["queued"]))

    def test_herdr_failing_before_typing(self):
        aid = self.queued()
        # the screen first: the list error stays in force once set
        for call in (("pane", "read"), ("agent", "list")):
            with self.subTest(call=call):
                self.herdr.respond(*call, error="server_unavailable")
                self.assertEqual(deliver.flush(aid), "held:unknown")
                self.assertEqual((self.typed(), self.states()), ([], ["queued"]))

    def test_a_draft_started_between_the_two_reads(self):
        self.herdr.set_screen("w1:p1", EMPTY, DRAFT)
        self.assertEqual(deliver.flush(self.queued()), "held:draft")
        self.assertEqual((self.typed(), self.states()), ([], ["queued"]))

    def test_the_last_check_follows_the_claim_and_precedes_the_typing(self):
        states, read = [], herdr_api.screen

        def screen_read(pane_id):
            states.extend(self.states())
            return read(pane_id)

        aid = self.queued()
        with mock.patch.object(herdr_api, "screen", screen_read):
            self.assertEqual(deliver.flush(aid), "sent")
        self.assertEqual(states, ["queued", "queued", "sending"])
        self.assertEqual([c[:2] for c in self.herdr.calls()[-3:]],
                         [["agent", "list"], ["pane", "read"], ["agent", "prompt"]])

    def during_the_pause(self, change):
        return mock.patch.object(deliver, "sleep", lambda _: change())

    def test_a_change_before_typing_puts_the_message_back(self):
        def agents(*found):
            return lambda: self.herdr.set_agents(list(found))

        cases = {
            "focused": ("focused", agents(agent(focused=True))),
            "another session": ("changed", agents(agent(session="s2"))),
            "moved": ("changed", agents(agent(pane_id="w2:p9"))),
            "gone": ("gone", agents()),
            "blocked": ("blocked", agents(agent(status="blocked"))),
            "draft": ("draft", lambda: self.herdr.set_screen("w1:p1", EMPTY, DRAFT)),
            # last: the error stays in force once set
            "herdr fails": ("unknown", lambda: self.herdr.respond(
                "agent", "list", error="server_unavailable")),
        }
        aid = self.queued()
        for case, (reason, change) in cases.items():
            with self.subTest(case=case):
                self.herdr.set_agents([agent()])
                self.herdr.set_screen("w1:p1", EMPTY)
                store.update(lambda reg: reg["assignments"][aid].update(pane_id="w1:p1"))
                with self.during_the_pause(change):
                    self.assertEqual(deliver.flush(aid), f"held:{reason}")
                self.assertEqual((self.typed(), self.states()), ([], ["queued"]))

    def test_the_typing_follows_the_latest_status(self):
        aid = self.queued()
        with self.during_the_pause(lambda: self.herdr.set_agents([agent(status="working")])):
            self.assertEqual(deliver.flush(aid), "sent")
        self.assertEqual(self.typed(), [["agent", "prompt", "w1:p1", self.line()]])

    def test_a_session_rebound_while_waiting_for_the_lock(self):
        aid = self.queued()
        rebind = lambda *_: store.update(
            lambda reg: reg["assignments"][aid].update(session_id="s2"))
        with mock.patch.object(deliver, "fcntl", mock.Mock(flock=rebind)):
            self.assertEqual(deliver.flush(aid), "held:changed")
        self.assertEqual((self.typed(), self.states()), ([], ["queued"]))

    def test_a_dropped_message_is_passed_over_and_never_overdue(self):
        aid = self.queued()
        store.add_message(aid, "message", "druga")
        store.drop_message(aid, 1)
        self.assertEqual(deliver.flush(aid), "sent")
        self.assertEqual([c[3] for c in self.typed()], [self.line(n=2)])
        self.assertEqual([m["n"] for m in deliver.overdue(self.clock + 3600)], [2])

    def test_a_moved_session_is_followed(self):
        self.herdr.set_agents([agent(session="s2"), agent(pane_id="w2:p9", name=None)])
        self.herdr.set_screen("w2:p9", EMPTY)
        self.assertEqual(deliver.flush(self.queued()), "sent")
        self.assertEqual([c[2] for c in self.typed()], ["w2:p9"])
        self.assertEqual(self.assignment()["pane_id"], "w2:p9")

    def test_session_id_and_state_are_saved_before_typing(self):
        seen = []

        def prompt(target, text, working):
            seen.append((self.assignment()["session_id"], self.states()))
            return "started"

        aid = self.queued(session=None)
        with mock.patch.object(herdr_api, "prompt", prompt):
            self.assertEqual(deliver.flush(aid), "sent")
        self.assertEqual(seen, [("s1", ["sending"])])

    def test_one_message_per_flush_in_order(self):
        aid = self.queued()
        store.add_message(aid, "message", "druga")
        self.assertEqual(deliver.flush(aid), "sent")
        self.assertEqual(self.states(), ["sent", "queued"])
        self.assertEqual(deliver.flush(aid), "sent")
        self.assertEqual([c[3] for c in self.typed()], [self.line(n=1), self.line(n=2)])
        self.assertEqual(deliver.flush(aid), "nothing")

    def test_a_message_left_in_sending_is_not_typed_again(self):
        aid = self.queued()
        store.set_message(aid, 1, state="sending", typed_at=self.clock)
        self.assertEqual(deliver.flush(aid), "nothing")
        store.add_message(aid, "message", "druga")
        self.assertEqual(deliver.flush(aid), "sent")
        self.assertEqual([c[3] for c in self.typed()], [self.line(n=2)])
        self.assertEqual(self.states(), ["sending", "sent"])

    def test_a_failure_after_typing_began(self):
        aid = self.queued()
        self.herdr.respond("agent", "prompt", error="server_unavailable")
        self.assertEqual(deliver.flush(aid), "held:unknown")
        self.assertEqual(self.states(), ["sending"])
        self.assertEqual(deliver.flush(aid), "nothing")
        self.assertEqual(len(self.typed()), 1)

    def test_a_refused_prompt_typed_nothing_and_stays_queued(self):
        self.herdr.respond("agent", "prompt", error="agent_blocked")
        self.assertEqual(deliver.flush(self.queued()), "held:blocked")
        self.assertEqual(self.states(), ["queued"])

    def test_an_acknowledgement_that_arrives_during_typing_is_kept(self):
        aid = self.queued()

        def prompt(target, text, working):
            store.set_message(aid, 1, state="received")
            return "started"

        with mock.patch.object(herdr_api, "prompt", prompt):
            self.assertEqual(deliver.flush(aid), "sent")
        self.assertEqual(self.states(), ["received"])

    def test_a_message_dropped_while_the_composer_is_read_is_not_typed(self):
        aid = self.queued()
        with mock.patch.object(deliver, "sleep", lambda _: store.close_assignment(aid)):
            self.assertEqual(deliver.flush(aid), "nothing")
        self.assertEqual((self.typed(), self.states()), ([], ["dropped"]))

    def test_nothing_is_typed_or_overdue_for_a_closed_assignment(self):
        aid = self.queued()
        self.assertEqual(deliver.flush(aid), "sent")
        store.close_assignment(aid)
        self.assertEqual(deliver.flush(aid), "nothing")
        self.assertEqual(deliver.flush_all(), {})
        self.assertEqual(deliver.overdue(self.clock + 3600), [])
        self.assertEqual(len(self.typed()), 1)

    def test_a_message_put_back_after_the_close_is_never_typed(self):
        aid, read = self.queued(), herdr_api.screen

        def screen_read(pane_id):
            if self.states() != ["sending"]:
                return read(pane_id)
            store.close_assignment(aid)
            return DRAFT

        with mock.patch.object(herdr_api, "screen", screen_read):
            self.assertEqual(deliver.flush(aid), "held:draft")
        self.assertEqual(deliver.flush(aid), "nothing")
        self.assertEqual(deliver.overdue(self.clock + 3600), [])
        self.assertEqual(self.typed(), [])

    def test_an_approval_overtaken_by_a_brief_after_the_claim_is_never_typed(self):
        read = herdr_api.screen
        for case, frame in {"the recheck holds it": DRAFT, "it lets it pass": EMPTY}.items():
            with self.subTest(case):
                aid = store.new_assignment("eksport", "/repo", "zrób")
                store.update(lambda reg: reg["assignments"][aid].update(
                    session_id=f"s-{aid}", pane_id="w1:p1"))
                store.approve(aid, "tak", "to")
                store.add_message(aid, "approval", "x")
                self.herdr.set_agents([agent("w1:p1", f"s-{aid}")])
                self.herdr.set_screen("w1:p1", EMPTY)
                reads = []

                def overtake(*args, **kwargs):
                    reads.append(1)
                    if len(reads) == 3:  # after the claim
                        store.add_message(aid, "brief", "y")
                        self.herdr.set_screen("w1:p1", frame)
                    return read(*args, **kwargs)

                before = len(self.typed())
                with mock.patch.object(herdr_api, "screen", overtake):
                    self.assertEqual(deliver.flush(aid), "nothing")
                self.assertEqual([m["state"] for m in store.messages(aid)], ["dropped", "queued"])
                self.assertEqual(len(self.typed()), before)

    def test_an_approval_a_delivery_put_back_as_overtaken_waits_again_without_that_brief(self):
        aid = store.new_assignment("eksport", "/repo", "zrób")
        store.approve(aid, "tak", "to")
        store.add_message(aid, "brief", "x")
        store.set_message(aid, 1, state="sent")
        store.add_message(aid, "approval", "x")
        store.set_message(aid, 2, state="sending")
        store.add_message(aid, "brief", "y")
        deliver._move(aid, 2, "sending", state="queued")
        self.assertEqual(store.messages(aid)[1]["state"], "dropped")
        store.drop_message(aid, 3)
        self.assertEqual(store.messages(aid)[1]["state"], "queued")

    def test_an_approval_withdrawn_after_the_claim_is_never_typed(self):
        read = herdr_api.screen

        def blocked(*_, **__):
            take_back(aid)
            raise herdr_api.HerdrError("agent_blocked")

        # what the recheck reads, or herdr refusing the prompt itself
        cases = {"the recheck holds it": DRAFT, "the recheck lets it pass": EMPTY,
                 "herdr refuses it": None}
        typed = []
        ways = {"drop of the approval message": lambda aid: store.drop_message(aid, 2),
                "withdraw": lambda aid: typed.append([m["n"] for m in store.withdraw(aid)[1]])}
        for (way, take_back), (case, frame) in itertools.product(ways.items(), cases.items()):
            with self.subTest(way=way, case=case):
                aid = self.new()
                store.approve(aid, "rób", "eksport")
                store.add_message(aid, "brief", "a")
                store.add_message(aid, "approval", "b")

                def screen_read(pane_id):
                    if frame is None or self.states(aid)[0] != "sending":
                        return read(pane_id)
                    take_back(aid)
                    return frame

                with mock.patch.object(herdr_api, "screen", screen_read), mock.patch.object(
                        herdr_api, "prompt", blocked if frame is None else herdr_api.prompt):
                    deliver.flush(aid)
                self.assertEqual(self.states(aid), ["dropped", "dropped"])
                self.assertEqual(deliver.flush(aid), "nothing")
                self.assertEqual(self.typed(), [])
        # the brief was in `sending`, so whether it gets typed could not yet be told
        self.assertEqual(typed, [[1]] * len(cases))

    def test_a_message_claimed_while_approvals_are_withdrawn_is_never_typed(self):
        read = herdr_api.screen

        def blocked(*_, **__):
            store.withdraw(aid)
            raise herdr_api.HerdrError("agent_blocked")

        cases = {"the recheck holds it": DRAFT, "the recheck lets it pass": EMPTY,
                 "herdr refuses it": None}
        for case, frame in cases.items():
            with self.subTest(case):
                self.herdr.set_screen("w1:p1", EMPTY)
                aid = self.new()
                seq = store.add_event(aid, "question", "który?")
                store.add_message(aid, "message", "treść", answers=seq)
                before = len(self.typed())

                def screen_read(pane_id):
                    if frame is None or self.states(aid) != ["sending"]:
                        return read(pane_id)
                    store.withdraw(aid)
                    return frame

                with mock.patch.object(herdr_api, "screen", screen_read), mock.patch.object(
                        herdr_api, "prompt", blocked if frame is None else herdr_api.prompt):
                    deliver.flush(aid)
                self.assertEqual((self.states(aid), len(self.typed())), (["dropped"], before))
                self.assertEqual([q["seq"] for q in store.open_questions(aid)], [seq])
                # what is sent after the withdrawal still goes out
                store.add_message(aid, "message", "stop")
                self.assertEqual(deliver.flush(aid), "sent")

    def flush_at_once(self, *aids) -> list:
        """One process per assignment id; none types until all have asked for the lock."""
        asked = str(self.temp_dir() / "asked")
        running = [subprocess.Popen(
            [sys.executable, "-c", FLUSH, SCRIPTS, aid, asked, str(len(aids))],
            stdout=subprocess.PIPE, encoding="utf-8") for aid in aids]
        return sorted(process.communicate(timeout=30)[0].strip() for process in running)

    def test_two_processes_type_once(self):
        aid = self.queued()
        self.assertEqual(self.flush_at_once(aid, aid), ["nothing", "sent"])
        self.assertEqual(len(self.typed()), 1)

    def test_two_assignments_of_one_session_take_turns(self):
        self.assertEqual(self.flush_at_once(self.queued(), self.queued()), ["sent", "sent"])
        steps = [c[1] for c in self.herdr.calls() if c[1] in ("read", "prompt")]
        self.assertEqual(steps, ["read", "read", "read", "prompt"] * 2)


class UnsubmittedTest(DeliverCase):
    """herdr pasted the text and did not see it submitted."""

    def flush(self, *after, error="agent_prompt_stalled") -> str:
        aid = self.queued()
        self.herdr.respond("agent", "prompt", error=error)
        frames = [screen(self.line()) if frame == "ours" else frame for frame in after]
        self.herdr.set_screen("w1:p1", EMPTY, EMPTY, EMPTY, *frames)
        return deliver.flush(aid)

    def test_our_doorbell_in_the_composer_gets_enter_only(self):
        self.assertEqual(self.flush("ours", EMPTY), "sent")
        self.assertEqual(self.keys(), [["w1:p1", "enter"]])
        self.assertEqual([c[1] for c in self.typed()], ["prompt", "send-keys"])
        self.assertEqual(self.states(), ["sent"])

    def test_enter_is_sent_at_most_twice(self):
        self.assertEqual(self.flush("ours"), "held:draft")
        self.assertEqual(deliver.flush("A1"), "nothing")
        self.assertEqual([c[1] for c in self.typed()], ["prompt", "send-keys", "send-keys"])
        self.assertEqual(self.states(), ["sending"])

    def test_no_enter_once_the_session_is_not_ready_for_it(self):
        cases = {
            "changed": agent(session="s2"),
            "blocked": agent(status="blocked"),
            "focused": agent(focused=True),
        }
        for reason, found in cases.items():
            with self.subTest(reason=reason):
                self.herdr.set_agents([agent()])
                aid = self.queued()
                self.herdr.respond("agent", "prompt", error="agent_prompt_stalled")
                ours = screen(self.line(aid))
                self.herdr.set_screen("w1:p1", EMPTY, EMPTY, EMPTY, ours)
                pauses = []

                def pause(_):
                    pauses.append(1)
                    if len(pauses) > 1:  # the first is between the composer reads
                        self.herdr.set_agents([found])

                with mock.patch.object(deliver, "sleep", pause):
                    self.assertEqual(deliver.flush(aid), f"held:{reason}")
                self.assertEqual((self.keys(), self.states(aid)), ([], ["sending"]))

    def test_already_submitted(self):
        self.assertEqual(self.flush(EMPTY), "sent")
        self.assertEqual((self.keys(), self.states()), ([], ["sent"]))

    def test_other_text_is_left_alone(self):
        for case, shown, reason in (("a draft", DRAFT, "draft"), ("a dialog", DIALOG, "unknown"),
                                    ("a paste, maybe the owner's",
                                     screen("[Pasted text #1]"), "draft")):
            with self.subTest(case=case):
                aid = self.queued()
                self.herdr.respond("agent", "prompt", error="agent_prompt_stalled")
                self.herdr.set_screen("w1:p1", EMPTY, EMPTY, EMPTY, shown)
                self.assertEqual(deliver.flush(aid), f"held:{reason}")
                self.assertEqual((self.keys(), self.states(aid)), ([], ["sending"]))

    def test_an_unconfirmed_prompt_gets_no_key(self):
        self.assertEqual(self.flush("ours", error="timeout"), "held:draft")
        self.assertEqual((self.keys(), self.states()), ([], ["sending"]))


class FlushAllTest(DeliverCase):
    def test_every_assignment_with_a_queued_message(self):
        self.herdr.set_agents([agent(), agent(pane_id="w1:p2", session="s2", focused=True)])
        sent = self.queued()
        held = self.queued(session="s2", pane_id="w1:p2")
        self.new()
        self.assertEqual(deliver.flush_all(), {sent: "sent", held: "held:focused"})


class OverdueTest(DeliverCase):
    def overdue(self, after) -> list:
        return [(m["aid"], m["n"]) for m in deliver.overdue(self.clock + after)]

    def test_queued_sending_or_unacknowledged_for_over_15_minutes(self):
        aid = self.new()
        for n in range(1, 5):
            store.add_message(aid, "message", f"{n}")
        self.clock += 600
        store.set_message(aid, 2, state="sending", typed_at=self.clock)
        store.set_message(aid, 3, state="sent", typed_at=self.clock)
        store.set_message(aid, 4, state="received")
        self.assertEqual(self.overdue(300), [])
        self.assertEqual(self.overdue(301), [(aid, 1)])
        self.assertEqual(self.overdue(901), [(aid, 1), (aid, 2), (aid, 3)])


if __name__ == "__main__":
    unittest.main()
