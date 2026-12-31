from __future__ import annotations

import os
import threading
import unittest
from pathlib import Path
from unittest import mock

import helpers
from helpers import RULE, HerdrCase, composer_screen

import deliver
import herdr_api
import notifier
import role
import sessions
import store
import view
import waiter

FIXTURES = Path(__file__).resolve().parent / "fixtures"
EMPTY = composer_screen()


def fixture(name: str) -> str:
    return (FIXTURES / name).read_bytes().decode("utf-8")


def question(second: str = "Nie") -> str:
    return "\n".join([RULE, "  Ask · Wydruk", "", "  Drukować?", "  ❯ 1. Tak", f"    2. {second}",
                      "    3. Type something else", "",
                      "  ↑/↓ to navigate · enter to select · esc to cancel"]) + "\n"


def agent(pane_id="w1:p1", session="s1", name="docs", status="idle", kind="claude",
          seq=3, focused=False):
    found = helpers.agent(pane_id, session, status, agent=kind, state_change_seq=seq,
                          focused=focused)
    return {**found, "name": name}  # some cases read it back, also when there is none


class Case(HerdrCase):
    def setUp(self):
        super().setUp()
        self.project = str(self.temp_dir())
        self.home = os.path.join(self.project, "state")
        self.patch(mock.patch.dict(os.environ, {**self.herdr.env, "ASYSTENT_HOME": self.home}))
        self.patch(self.herdr.in_process())
        self.patch(mock.patch.object(deliver, "sleep", lambda _: None))

    def new(self, title="eksport", approved=True, brief=True) -> str:
        aid = store.new_assignment(title, self.project, "zrób to")
        if approved:
            store.approve(aid, "tak", "wymagania")
            if brief:
                store.add_message(aid, "brief", "treść")
        return aid

    def tied(self, session="s1", pane_id="w1:p1", name="docs") -> str:
        aid = self.new(brief=False)
        self.tie(aid, session_id=session, pane_id=pane_id, agent=name)
        return aid

    def pane(self, pane_id, cwd="project"):
        """A pane `pane get` knows, in the project unless said otherwise; None hides it."""
        folder = self.project if cwd == "project" else cwd
        self.herdr.set_pane(pane_id, tab_id="w1:t1", **({"cwd": folder} if folder else {}))

    def tie(self, aid, **fields):
        store.update(lambda reg: reg["assignments"][aid].update(fields))

    def refused(self, fn, *args, says=""):
        with self.assertRaises(sessions.Refused) as caught:
            fn(*args)
        self.assertIn(says, str(caught.exception))

    def in_thread(self, fn, *args) -> tuple[threading.Thread, list]:
        """A not yet started call and the list its outcome lands in."""
        outcome = []

        def run():
            try:
                fn(*args)
                outcome.append("done")
            except sessions.Refused:
                outcome.append("refused")

        return threading.Thread(target=run, daemon=True), outcome


class OpenTest(Case):
    def test_a_missing_workspace_is_created_and_its_pane_used(self):
        aid = self.new()
        self.assertEqual(sessions.open_session(aid, "csv", "atlas"),
                         {"pane_id": "w9:p1", "status": "idle", "dropped": []})
        self.assertEqual(self.calls("workspace", "create"), [
            ["workspace", "create", "--label", "atlas", "--cwd", self.project, "--no-focus"]])
        self.assertEqual(self.calls("tab"), [])
        self.assertEqual(self.calls("agent", "start"), [
            ["agent", "start", "csv", "--kind", "claude", "--pane", "w9:p1"]])
        found = self.assignment()
        self.assertEqual((found["agent"], found["pane_id"], found["session_id"], found["left_tab"]),
                         ("csv", "w9:p1", "session-csv", None))
        self.assertEqual(self.calls("pane", "report-metadata"), [[
            "pane", "report-metadata", "w9:p1", "--source", "asystent",
            "--token", "task=A1 eksport", "--token", "stage=start"]])
        self.assertEqual((self.calls("agent", "prompt"), found["messages"][0]["state"]),
                         ([], "queued"))

    def test_an_existing_workspace_gets_a_new_tab(self):
        self.herdr.set_workspaces([{"workspace_id": "w1", "label": "inne"},
                                   {"workspace_id": "w2", "label": "atlas"}])
        sessions.open_session(self.new(), "csv", "atlas")
        self.assertEqual(self.calls("tab", "create"), [[
            "tab", "create", "--workspace", "w2", "--cwd", self.project, "--label", "csv",
            "--no-focus"]])
        self.assertEqual(self.calls("workspace", "create"), [])

    def test_what_is_refused_creates_nothing(self):
        self.herdr.set_agents([agent(), agent("w1:p2", "s2", "trasy")])
        running, cleared, ready = self.new(), self.new(), self.new()
        self.tie(running, session_id="s1", pane_id="w1:p1", agent="docs")
        self.tie(cleared, session_id="before-clear", pane_id="w1:p2", agent="trasy")
        cases = {
            "no approval": (self.new(approved=False), "csv", "approval"),
            "no brief": (self.new(brief=False), "csv", "brief"),
            "brief already typed": (self.new(), "csv", "brief"),
            "no such assignment": ("A99", "csv", "unknown assignment"),
            "closed": (self.new(), "csv", "closed"),
            "no project folder": (self.new(), "csv", "not a directory"),
            "a relative project": (self.new(), "csv", "not a directory"),
            "cleared in the worker": (cleared, "pdf", "already has a session"),
            "already running": (running, "csv", "already has a session"),
            "name of a live agent": (ready, "trasy", "in use"),
            "name of another assignment": (ready, "mapy", "in use"),
            **{f"name {name!r}": (ready, name, "name")
               for name in ("Csv", "1a", "a" * 33, "a b", "a.b", "")},
        }
        store.set_message(cases["brief already typed"][0], 1, state="sent")
        store.close_assignment(cases["closed"][0])
        self.tie(cases["no project folder"][0], project=self.project + "/none")
        self.tie(cases["a relative project"][0], project=".")
        self.tied(session="gone", pane_id="w5:p5", name="mapy")
        for case, (aid, name, says) in cases.items():
            with self.subTest(case=case):
                self.refused(sessions.open_session, aid, name, "atlas", says=says)
        self.assertEqual(
            [c for c in self.herdr.calls() if c[1] in ("create", "start")], [])

    def four_at_work(self) -> None:
        """Three herdr shows working and one that only its report does."""
        others = [agent(f"w1:p{n}", f"s{n}", f"n{n}", status="working") for n in (1, 2, 3)]
        self.herdr.set_agents([*others, agent("w1:p4", "s4", "n4")])
        self.tie(self.tied("s4", "w1:p4", "n4"), state="working")

    def test_a_sixth_working_session_needs_force(self):
        self.four_at_work()
        self.herdr.set_agents([*herdr_api.agents(), agent("w1:p5", "s5", "n5", status="working")])
        aid = self.new()
        self.refused(sessions.open_session, aid, "csv", "atlas", says="5")
        self.assertEqual(self.calls("workspace"), [])
        self.assertEqual(sessions.open_session(aid, "csv", "atlas", True)["status"], "idle")

    def test_two_opens_at_once_take_one_place_and_one_name(self):
        for case, names in (("the last place", ("csv", "pdf")), ("one name", ("mapy", "mapy"))):
            with self.subTest(case=case):
                if case == "the last place":
                    self.four_at_work()
                else:
                    self.herdr.set_agents([])
                first, second = self.new(), self.new()
                other, outcome = self.in_thread(sessions.open_session, second, names[1], "atlas")
                call = herdr_api.call

                def interrupted(*args, **kwargs):
                    # the first has checked and not yet taken anything
                    if args[:2] == ("workspace", "list") and other.ident is None:
                        other.start()
                        other.join(0.2)
                    return call(*args, **kwargs)

                with mock.patch.object(herdr_api, "call", interrupted):
                    sessions.open_session(first, names[0], "atlas")
                other.join(5)
                self.assertEqual(outcome, ["refused"])

    def test_a_start_held_at_a_trust_prompt_is_followed_by_the_waiter_to_its_quiet(self):
        clock = [1_000_000.0]
        self.patch(mock.patch.object(store, "now", lambda: clock[0]))
        self.patch(mock.patch.object(
            waiter, "pause", lambda _, seconds: clock.__setitem__(0, clock[0] + seconds) or []))
        self.patch(mock.patch.object(role, "claude_pid", lambda: None))
        self.patch(mock.patch.object(notifier, "show", lambda *_: None))
        store.update(lambda reg: reg.update(assistant={"session_id": "me", "pane_id": "w1:p0"}))
        self.herdr.respond("agent", "start", error="agent_not_ready")
        self.herdr.set_screen("w9:p1", fixture("trust.ansi"))
        aid = self.new()
        self.assertEqual(sessions.open_session(aid, "csv", "atlas"),
                         {"pane_id": "w9:p1", "status": "blocked", "dropped": []})
        found = self.assignment()
        self.assertEqual((found["agent"], found["pane_id"], found["session_id"]),
                         ("csv", "w9:p1", None))
        [event] = store.unacked()
        self.assertEqual((event["aid"], event["kind"], event["pane"]), (aid, "blocked", "w9:p1"))
        self.assertIn("Trust this folder?", event["text"])
        self.assertEqual(len(self.calls("pane", "report-metadata")), 1)

        self.herdr.set_agents([agent("w9:p1", None, "csv", status="blocked")])
        woken = waiter.wait("me")[1]
        self.assertIn(f"{aid} session csv blocked: ", woken)
        self.assertNotIn("pane_blocked", woken)
        self.assertIn(f"{aid} session csv pane_blocked: ", waiter.wait("me")[1])
        store.ack(store.unacked()[-1]["seq"])
        self.assertIn("renewal", waiter.wait("me", max_s=30)[1])
        self.assertEqual(self.calls("agent", "prompt"), [])

        # the owner accepts; the waiter types the brief and watches the session stop
        self.herdr.set_agents([agent("w9:p1", "new", "csv", seq=4)])
        self.herdr.set_screen("w9:p1", EMPTY)
        accepted = clock[0]
        code, woken = waiter.wait("me", max_s=900)
        self.assertEqual(code, 2)
        self.assertIn(f"{aid} session csv quiet: ", woken)
        self.assertEqual([c[2] for c in self.calls("agent", "prompt")], ["w9:p1"])
        found = self.assignment()
        self.assertEqual((found["session_id"], found["messages"][0]["state"]), ("new", "sent"))
        self.assertAlmostEqual(clock[0] - accepted, waiter.QUIET_S, delta=20)

    def test_a_delivery_under_way_cannot_put_its_message_back_ahead_of_the_brief(self):
        aid = self.tied()
        store.add_message(aid, "message", "stare")
        store.add_message(aid, "brief", "nowy")
        self.herdr.set_screen("w1:p1", EMPTY)
        self.herdr.set_agents([agent()])
        other, outcome = self.in_thread(sessions.open_session, aid, "csv", "atlas")
        agents = herdr_api.agents

        def gone_after_the_claim():
            if other.ident is None and store.messages(aid)[0]["state"] == "sending":
                self.herdr.set_agents([])
                other.start()
                other.join(0.2)
            return agents()

        with mock.patch.object(herdr_api, "agents", gone_after_the_claim):
            deliver.flush(aid)
        other.join(5)
        self.assertEqual(outcome, ["done"])
        self.assertEqual([m["state"] for m in store.messages(aid)], ["dropped", "queued"])

    def failed_start(self) -> str:
        self.herdr.respond("agent", "start", error="agent_start_failed")
        aid = self.new()
        self.refused(sessions.open_session, aid, "csv", "atlas", says="tab w9:t1 (pane w9:p1)")
        self.assertEqual(self.assignment(aid)["left_tab"], {"tab_id": "w9:t1", "pane_id": "w9:p1"})
        self.herdr.forget_replies()
        return aid

    def test_a_second_try_uses_the_tab_a_failed_start_left(self):
        aid = self.failed_start()
        self.assertEqual(sessions.open_session(aid, "csv", "atlas")["pane_id"], "w9:p1")
        self.assertEqual(len(self.calls("workspace", "create")), 1)
        self.assertEqual(self.calls("tab"), [])
        self.assertIsNone(self.assignment()["left_tab"])

    def test_a_left_tab_that_is_gone_or_taken_is_not_used_again(self):
        cases = {
            "closed": lambda: self.herdr.set_pane("w9:p1"),
            "another folder": lambda: self.herdr.set_pane("w9:p1", cwd="/elsewhere"),
            "a folder herdr does not show": lambda: self.herdr.set_pane("w9:p1", cwd=None),
            "another tab under the same pane id": lambda: self.herdr.set_pane(
                "w9:p1", tab_id="w9:t7"),
            "something runs in it": lambda: self.herdr.set_agents([agent("w9:p1", "x", None)]),
        }
        for case, change in cases.items():
            with self.subTest(case=case):
                self.herdr.reset()
                aid = self.failed_start()
                change()
                self.assertEqual(sessions.open_session(aid, "csv", "atlas")["pane_id"], "w9:p2")
                store.close_assignment(aid)


class AdoptTest(Case):
    def setUp(self):
        super().setUp()
        store.update(lambda reg: reg.update(assistant={"session_id": "me"}))
        self.herdr.set_agents([agent(), agent("w1:p2", "s2", None),
                               agent("w1:p9", "me", "asystent")])
        for pane_id in ("w1:p1", "w1:p2"):
            self.pane(pane_id)

    def test_a_session_is_adopted_by_name_or_pane_id(self):
        for target, session, name in (("docs", "s1", "docs"), ("w1:p2", "s2", None)):
            with self.subTest(target=target):
                aid = self.new("stare", approved=False)
                sessions.adopt(aid, target)
                found = self.assignment(aid)
                self.assertEqual(
                    (found["session_id"], found["agent"], found["adopted"], found["approvals"],
                     found["project"]),
                    (session, name, True, [], self.project))
                [message] = found["messages"]
                self.assertEqual((message["kind"], message["state"]), ("adoption", "queued"))
                text = Path(message["path"]).read_text(encoding="utf-8")
                self.assertIn(f"{self.home}/bin/asystent report {aid} received", text)
                label = self.calls("pane", "report-metadata")[-1]
                self.assertEqual((label[2], label[6]), (found["pane_id"], f"task={aid} stare"))
        self.assertEqual(self.calls("agent", "prompt"), [])

    def test_control_characters_in_a_title_do_not_reach_the_sidebar(self):
        sessions.adopt(self.new("a\x00b\nc", approved=False), "docs")
        self.assertEqual(self.calls("pane", "report-metadata")[-1][6], "task=A1 a b c")

    def test_refusals(self):
        taken = self.tied("s1", "w1:p1", "docs")
        closed = self.new(approved=False)
        store.close_assignment(closed)
        aid = self.new(approved=False)
        approved, written = self.new(brief=False), self.new(approved=False)
        store.add_message(written, "message", "treść")
        self.herdr.set_agents([*herdr_api.agents(), agent("w1:p3", "s3", "kod", kind="codex"),
                               agent("w1:p4", None, "bezid")])
        cases = {
            "the assistant itself": (aid, "w1:p9", "assistant"),
            "a session with an assignment": (aid, "docs", taken),
            "a pane without an agent": (aid, "w7:p7", "no Claude session"),
            "another agent": (aid, "kod", "no Claude session"),
            "no session id": (aid, "bezid", "session id"),
            "an assignment that has a session": (taken, "w1:p2", "rebind"),
            "a closed assignment": (closed, "w1:p2", "closed"),
            "an assignment with an approval": (approved, "w1:p2", "approval"),
            "an assignment with a message": (written, "w1:p2", "message"),
        }
        for case, (into, target, says) in cases.items():
            with self.subTest(case=case):
                self.refused(sessions.adopt, into, target, says=says)
        # after /clear the pane is still that assignment's, named or not
        for name, target in (("docs", "docs"), (None, "w1:p1")):
            with self.subTest(name=name):
                self.tie(taken, agent=name)
                self.herdr.set_agents([agent(session="s1-after", name=name)])
                self.refused(sessions.adopt, aid, target, says=taken)
                self.refused(sessions.adopt, taken, target, says="rebind")
        # the assistant's pane, before the register learns its new session id
        store.update(lambda reg: reg["assistant"].update(pane_id="w1:p9"))
        self.herdr.set_agents([agent("w1:p9", "me-after", "asystent")])
        self.refused(sessions.adopt, aid, "w1:p9", says="assistant")
        self.assertEqual(self.assignment(aid)["messages"], [])

    def test_the_pane_a_session_has_left_is_free(self):
        self.tied("s1", "w1:p1", None)
        self.herdr.set_agents([agent("w3:p1", "s1", None), agent("w1:p1", "s7", None)])
        aid = self.new(approved=False)
        sessions.adopt(aid, "w1:p1")
        self.assertEqual(self.assignment(aid)["session_id"], "s7")


class RebindTest(Case):
    def test_the_same_work_is_followed_to_its_new_session_id_or_pane(self):
        cases = {
            "after /clear": agent("w1:p1", "s1-after", None),
            "the same name elsewhere": agent("w2:p1", "s1-after", "docs"),
            "resumed in another tab": agent("w2:p1", "s1", None),
        }
        inside = os.path.join(self.project, "src")
        for case, found in cases.items():
            with self.subTest(case=case):
                aid = self.tied()
                self.herdr.set_agents([found])
                self.pane(found["pane_id"], inside)
                sessions.rebind(aid, found["pane_id"])
                tied = self.assignment(aid)
                self.assertEqual(
                    (tied["session_id"], tied["pane_id"], tied["agent"]),
                    (found["agent_session"]["value"], found["pane_id"], found["name"]))
                store.close_assignment(aid)

    def test_no_other_session_gets_the_assignment(self):
        aid = self.tied()
        never, failed = self.new(), self.new()
        self.tie(failed, agent="csv", pane_id="w9:p1",
                 left_tab={"tab_id": "w9:t1", "pane_id": "w9:p1"})
        here = agent(session="s1-after")
        cases = {
            "an unrelated session": (
                aid, [agent("w3:p3", "x", "inne")], "project", "all differ"),
            "the old session still runs": (
                aid, [agent("w2:p2", "s1", None), agent("w1:p1", "x", "docs")], "project",
                "in w2:p2"),
            "another folder": (aid, [here], "/elsewhere", "/elsewhere"),
            "beside the project": (aid, [here], self.project + "-obok", "-obok"),
            "a folder herdr does not show": (aid, [here], None, "folder"),
            "an assignment never opened": (
                never, [agent("w3:p3", "x", "inne")], "project", "no session ever"),
            "a start that failed": (
                failed, [agent("w9:p1", "x", None)], "project", "no session ever"),
        }
        before = store.load()["assignments"]
        for case, (into, agents, cwd, says) in cases.items():
            with self.subTest(case=case):
                self.herdr.set_agents(agents)
                self.herdr.reset_panes()
                self.pane(agents[-1]["pane_id"], cwd)
                self.refused(sessions.rebind, into, agents[-1]["pane_id"], says=says)
        self.assertEqual(store.load()["assignments"], before)

    def test_not_to_the_assistant_or_to_another_assignments_session(self):
        store.update(lambda reg: reg.update(assistant={"session_id": "me"}))
        aid = self.tied()
        other = self.tied("s2", "w1:p2", "trasy")
        self.herdr.set_agents([agent("w1:p2", "s2", "trasy"), agent("w1:p9", "me", "asystent")])
        self.refused(sessions.rebind, aid, "trasy", says=other)
        self.refused(sessions.rebind, aid, "w1:p9", says="assistant")
        self.assertEqual(self.assignment()["session_id"], "s1")

    def test_a_flush_under_way_cannot_write_the_old_session_back(self):
        aid = self.tied()
        store.add_message(aid, "message", "treść")
        self.herdr.set_agents([agent("w1:p2", "s1", "docs")])
        self.herdr.set_screen("w1:p2", EMPTY)
        self.pane("w1:p2")
        other, outcome = self.in_thread(sessions.rebind, aid, "w1:p2")
        agents = herdr_api.agents

        def interrupted():
            # the flush has found the old session and not yet written where; then `/clear`
            found = agents()
            if other.ident is None:
                self.herdr.set_agents([agent("w1:p2", "s2", "docs")])
                other.start()
                other.join(0.2)
            return found

        with mock.patch.object(herdr_api, "agents", interrupted):
            deliver.flush(aid)
        other.join(5)
        self.assertEqual((outcome, self.assignment()["session_id"]), (["done"], "s2"))


class DialogTest(Case):
    def setUp(self):
        super().setUp()
        self.aid = self.tied()
        self.herdr.set_agents([agent(status="blocked")])
        self.herdr.set_screen("w1:p1", question())
        self.redraws, self.seconds = True, 0.0
        keys = herdr_api.keys

        def press(*args):
            keys(*args)
            if self.redraws:
                self.herdr.set_screen("w1:p1", EMPTY)

        def wait(seconds):
            self.seconds += seconds

        self.patch(mock.patch.object(herdr_api, "keys", press))
        self.patch(mock.patch.object(sessions, "sleep", wait))
        self.patch(mock.patch.object(sessions, "clock", lambda: self.seconds))

    def keys(self) -> list:
        return [c[2:] for c in self.calls("agent", "send-keys")]

    def test_a_question_is_shown_and_answered_with_one_key(self):
        dialog = sessions.show_dialog("docs")
        self.assertEqual(
            (dialog["kind"], dialog["header"], [o["key"] for o in dialog["options"]]),
            ("question", "Wydruk", ["1", "2"]))
        self.assertEqual(sessions.show_dialog("w1:p1"), dialog)
        sessions.answer_dialog("docs", dialog["fingerprint"], "2", "bez wydruku")
        self.assertEqual(self.keys(), [["w1:p1", "2"]])
        [event] = store.unacked()
        self.assertEqual((event["aid"], event["kind"], event["text"]),
                         (self.aid, "answer", 'owner: "bez wydruku"\nkey 2 in docs, labelled "Nie"'))
        calls = [c[:2] for c in self.herdr.calls()]
        sent = calls.index(["agent", "send-keys"])
        self.assertEqual(calls[sent - 2:sent], [["agent", "list"], ["pane", "read"]])

    def test_no_key_once_anything_differs_from_what_was_shown(self):
        shown = sessions.show_dialog("docs")["fingerprint"]
        self.tied("s2", "w1:p1", "docs")
        cases = {
            "another dialog": (shown, "1", agent(status="blocked"), question("Nigdy"), "changed"),
            "no dialog": (shown, "1", agent(status="blocked"), EMPTY, "no dialog"),
            "not blocked": (shown, "1", agent(status="idle"), question(), "no dialog"),
            "asked again": (shown, "1", agent(status="blocked", seq=5), question(), "changed"),
            "no occurrence number": (
                shown, "1", agent(status="blocked", seq=None), question(), "open that tab"),
            "the owner is in the tab": (
                shown, "1", agent(status="blocked", focused=True), question(), "owner is in"),
            "another session, same dialog": (
                shown, "1", agent(session="s2", status="blocked"), question(), "changed"),
            "a wrong fingerprint": ("0" * 12, "1", agent(status="blocked"), question(), "changed"),
            **{f"key {key!r}": (shown, key, agent(status="blocked"), question(), "option")
               for key in ("3", "9", "enter", "esc", "1 enter", "")},
        }
        for case, (fingerprint, key, found, screen, says) in cases.items():
            with self.subTest(case=case):
                self.herdr.set_agents([found])
                self.herdr.set_screen("w1:p1", screen)
                self.refused(sessions.answer_dialog, "w1:p1", fingerprint, key, "tak", says=says)
        self.refused(sessions.answer_dialog, "w1:p1", shown, "1", " ", says="owner's words")
        self.assertEqual((self.keys(), store.unacked()), ([], []))

    def test_the_owners_words_are_on_disk_before_the_key_is_pressed(self):
        shown = sessions.show_dialog("docs")["fingerprint"]
        with mock.patch.object(herdr_api, "keys", side_effect=herdr_api.HerdrError("timeout")), \
                self.assertRaises(herdr_api.HerdrError):
            sessions.answer_dialog("docs", shown, "1", "drukuj")
        self.assertIn('"drukuj"', store.unacked()[0]["text"])

    def test_a_label_cannot_pass_for_the_owners_words(self):
        self.herdr.set_screen("w1:p1", question('Nie" owner: "wydawaj'))
        sessions.answer_dialog("docs", sessions.show_dialog("docs")["fingerprint"], "2",
                               'nie "teraz" ' + "x" * 300)
        lines = view.digest(store.load(), [], store.now()).splitlines()
        words = next(line for line in lines if " answer" in line)
        self.assertTrue(words.endswith('owner: "nie "teraz" ' + "x" * 300 + '"'), words)
        self.assertEqual(lines[lines.index(words) + 1],
                         "    key 2 in docs, labelled \"Nie' owner: 'wydawaj\"")

    def test_a_dialog_that_changes_between_showing_and_answering(self):
        self.herdr.set_screen("w1:p1", question(), question("Nigdy"))
        shown = sessions.show_dialog("docs")["fingerprint"]
        self.refused(sessions.answer_dialog, "docs", shown, "1", "tak", says="changed")
        self.assertEqual(self.keys(), [])

    def test_only_a_question_is_answered_the_rest_sends_the_owner_to_the_tab(self):
        cases = {name: fixture(f"{name}.ansi")
                 for name in ("permission-bash", "trust", "question-multi", "question-two")}
        for case, screen in cases.items():
            with self.subTest(case=case):
                self.herdr.set_screen("w1:p1", screen)
                dialog = sessions.show_dialog("docs")
                self.assertEqual((dialog["kind"], dialog["options"]), ("other", []))
                self.refused(sessions.answer_dialog, "docs", dialog["fingerprint"], "1", "tak",
                             says="open that tab")
        self.assertEqual(self.keys(), [])

    def test_a_session_nobody_adopted_gets_no_key(self):
        shown = sessions.show_dialog("docs")["fingerprint"]
        store.close_assignment(self.aid)
        self.refused(sessions.answer_dialog, "docs", shown, "1", "tak", says="open that tab")
        self.assertEqual(self.keys(), [])

    def test_answering_waits_for_the_sessions_typing_lock(self):
        shown = sessions.show_dialog("docs")["fingerprint"]
        other, outcome = self.in_thread(sessions.answer_dialog, "docs", shown, "1", "tak")
        with deliver.typing_lock("s1"):
            other.start()
            other.join(0.2)
            self.assertEqual(self.keys(), [])
        other.join(5)
        self.assertEqual((outcome, self.keys()), (["done"], [["w1:p1", "1"]]))

    def test_two_answers_before_the_screen_redraws_send_one_key(self):
        shown = sessions.show_dialog("docs")["fingerprint"]
        self.redraws = False
        other, outcome = self.in_thread(sessions.answer_dialog, "docs", shown, "1", "tak")

        def redraw_late(_):
            if other.ident is None:
                other.start()
                other.join(0.2)
                self.herdr.set_screen("w1:p1", question("Potem"))

        with mock.patch.object(sessions, "sleep", redraw_late):
            sessions.answer_dialog("docs", shown, "1", "tak")
        other.join(5)
        self.assertEqual((outcome, self.keys()), (["refused"], [["w1:p1", "1"]]))

    def test_a_dialog_that_stays_after_the_key_is_reported(self):
        shown = sessions.show_dialog("docs")["fingerprint"]
        self.redraws = False
        self.refused(sessions.answer_dialog, "docs", shown, "1", "tak", says="still there")
        self.assertEqual(self.keys(), [["w1:p1", "1"]])
        self.assertAlmostEqual(self.seconds, 3, delta=0.31)

    def test_no_dialog_to_show(self):
        self.herdr.set_screen("w1:p1", EMPTY)
        self.refused(sessions.show_dialog, "docs", says="no dialog")

    def test_bring_owner_focuses_the_session(self):
        sessions.bring_owner("docs")
        self.assertEqual(self.calls("agent", "focus"), [["agent", "focus", "w1:p1"]])
        self.refused(sessions.bring_owner, "nikt", says="no Claude session")


if __name__ == "__main__":
    unittest.main()
