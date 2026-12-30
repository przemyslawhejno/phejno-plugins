from __future__ import annotations

import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from helpers import FakeHerdr

import deliver
import herdr_api
import sessions
import store

FIXTURES = Path(__file__).resolve().parent / "fixtures"
RULE = "─" * 60
EMPTY = f"{RULE}\n❯\u00a0\n{RULE}\n  ⏵⏵ auto mode on\n"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_bytes().decode("utf-8")


def question(second: str = "Nie") -> str:
    return "\n".join([RULE, "  Ask · Wydruk", "", "  Drukować?", "  ❯ 1. Tak", f"    2. {second}",
                      "    3. Type something else", "",
                      "  ↑/↓ to navigate · enter to select · esc to cancel"]) + "\n"


def agent(pane_id="w1:p1", session="s1", name="docs", status="idle", kind="claude"):
    found = {"agent": kind, "pane_id": pane_id, "name": name,
             "agent_status": status, "focused": False}
    if session:
        found["agent_session"] = {"value": session}
    return found


class Case(unittest.TestCase):
    def setUp(self):
        self.herdr = FakeHerdr()
        self.addCleanup(self.herdr.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = tmp.name
        self.home = os.path.join(tmp.name, "state")
        self.patch(mock.patch.dict(os.environ, {**self.herdr.env, "ASYSTENT_HOME": self.home}))
        self.patch(mock.patch.object(herdr_api, "subprocess", mock.Mock(
            run=self.herdr.run, TimeoutExpired=subprocess.TimeoutExpired)))
        self.patch(mock.patch.object(deliver, "sleep", lambda _: None))

    def patch(self, patcher):
        patcher.start()
        self.addCleanup(patcher.stop)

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

    def tie(self, aid, **fields):
        store.update(lambda reg: reg["assignments"][aid].update(fields))

    def assignment(self, aid="A1") -> dict:
        return store.load()["assignments"][aid]

    def calls(self, *prefix) -> list:
        return [c for c in self.herdr.calls() if c[:len(prefix)] == list(prefix)]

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
                         {"pane_id": "w9:p1", "status": "idle"})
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
        running, ready = self.new(), self.new()
        self.tie(running, session_id="s1", pane_id="w1:p1", agent="docs")
        cases = {
            "no approval": (self.new(approved=False), "csv", "approval"),
            "no brief": (self.new(brief=False), "csv", "brief"),
            "brief already typed": (self.new(), "csv", "brief"),
            "no such assignment": ("A99", "csv", "unknown assignment"),
            "closed": (self.new(), "csv", "closed"),
            "no project folder": (self.new(), "csv", "not a directory"),
            "already running": (running, "csv", "already has a session"),
            "name of a live agent": (ready, "trasy", "in use"),
            "name of another assignment": (ready, "mapy", "in use"),
            **{f"name {name!r}": (ready, name, "name")
               for name in ("Csv", "1a", "a" * 33, "a b", "a.b", "")},
        }
        store.set_message(cases["brief already typed"][0], 1, state="sent")
        store.close_assignment(cases["closed"][0])
        self.tie(cases["no project folder"][0], project=self.project + "/none")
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

    def test_a_trust_prompt_keeps_the_tab_and_the_brief_waits_for_the_owner(self):
        self.herdr.respond("agent", "start", error="agent_not_ready")
        self.herdr.set_screen("w9:p1", fixture("trust.ansi"))
        aid = self.new()
        self.assertEqual(sessions.open_session(aid, "csv", "atlas"),
                         {"pane_id": "w9:p1", "status": "blocked"})
        found = self.assignment()
        self.assertEqual((found["agent"], found["pane_id"], found["session_id"]),
                         ("csv", "w9:p1", None))
        [event] = store.unacked()
        self.assertEqual((event["aid"], event["kind"], event["pane"]), (aid, "blocked", "w9:p1"))
        self.assertIn("Trust this folder?", event["text"])
        self.assertEqual(len(self.calls("pane", "report-metadata")), 1)

        self.herdr.set_agents([agent("w9:p1", None, "csv", status="blocked")])
        self.assertEqual(deliver.flush(aid), "held:gone")
        self.herdr.set_agents([agent("w9:p1", "new", "csv")])
        self.herdr.set_screen("w9:p1", EMPTY)
        self.assertEqual(deliver.flush(aid), "sent")
        self.assertEqual([c[2] for c in self.calls("agent", "prompt")], ["w9:p1"])
        self.assertEqual(self.assignment()["session_id"], "new")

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

    def test_a_session_is_adopted_by_name_or_pane_id(self):
        for target, session, name in (("docs", "s1", "docs"), ("w1:p2", "s2", None)):
            with self.subTest(target=target):
                aid = self.new("stare", approved=False)
                sessions.adopt(aid, target)
                found = self.assignment(aid)
                self.assertEqual(
                    (found["session_id"], found["agent"], found["adopted"], found["approvals"]),
                    (session, name, True, []))
                [message] = found["messages"]
                self.assertEqual((message["kind"], message["state"]), ("adoption", "queued"))
                text = Path(message["path"]).read_text(encoding="utf-8")
                self.assertIn(f"{self.home}/bin/asystent report {aid} received", text)
                label = self.calls("pane", "report-metadata")[-1]
                self.assertEqual((label[2], label[6]), (found["pane_id"], f"task={aid} stare"))
        self.assertEqual(self.calls("agent", "prompt"), [])

    def test_refusals(self):
        taken = self.tied("s1", "w1:p1", "docs")
        closed = self.new(approved=False)
        store.close_assignment(closed)
        aid = self.new(approved=False)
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
        }
        for case, (into, target, says) in cases.items():
            with self.subTest(case=case):
                self.refused(sessions.adopt, into, target, says=says)
        # after /clear the same pane and name are still that assignment's
        self.herdr.set_agents([agent(session="s1-after")])
        self.refused(sessions.adopt, aid, "docs", says=taken)
        self.assertEqual(self.assignment(aid)["messages"], [])


class RebindTest(Case):
    def test_rebind_ties_the_assignment_to_the_new_session(self):
        aid = self.tied()
        self.herdr.set_agents([agent("w2:p1", "s1-after", "docs")])
        sessions.rebind(aid, "docs")
        found = self.assignment()
        self.assertEqual((found["session_id"], found["pane_id"], found["agent"]),
                         ("s1-after", "w2:p1", "docs"))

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
        self.herdr.set_agents([agent("w1:p2", "s1", None), agent("w1:p1", "s2", "docs")])
        self.herdr.set_screen("w1:p2", EMPTY)
        other, outcome = self.in_thread(sessions.rebind, aid, "w1:p1")
        agents = herdr_api.agents

        def interrupted():
            # the flush has read the assignment and not yet written where it found it
            found = agents()
            if other.ident is None:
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

    def keys(self) -> list:
        return [c[2:] for c in self.calls("agent", "send-keys")]

    def test_a_question_is_shown_and_answered_with_one_key(self):
        dialog = sessions.show_dialog("docs")
        self.assertEqual(
            (dialog["kind"], dialog["header"], [o["key"] for o in dialog["options"]]),
            ("question", "Wydruk", ["1", "2"]))
        self.assertEqual(sessions.show_dialog("w1:p1"), dialog)
        sessions.answer_dialog("docs", dialog["fingerprint"], "2")
        self.assertEqual(self.keys(), [["w1:p1", "2"]])
        self.assertEqual([c[:2] for c in self.herdr.calls()[-3:]],
                         [["agent", "list"], ["pane", "read"], ["agent", "send-keys"]])

    def test_no_key_once_anything_differs_from_what_was_shown(self):
        shown = sessions.show_dialog("docs")["fingerprint"]
        self.tied("s2", "w1:p1", "docs")
        cases = {
            "another dialog": (shown, "1", agent(status="blocked"), question("Nigdy"), "changed"),
            "no dialog": (shown, "1", agent(status="blocked"), EMPTY, "no dialog"),
            "not blocked": (shown, "1", agent(status="idle"), question(), "no dialog"),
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
                self.refused(sessions.answer_dialog, "w1:p1", fingerprint, key, says=says)
        self.assertEqual(self.keys(), [])

    def test_a_dialog_that_changes_between_showing_and_answering(self):
        self.herdr.set_screen("w1:p1", question(), question("Nigdy"))
        shown = sessions.show_dialog("docs")["fingerprint"]
        self.refused(sessions.answer_dialog, "docs", shown, "1", says="changed")
        self.assertEqual(self.keys(), [])

    def test_only_a_question_is_answered_the_rest_sends_the_owner_to_the_tab(self):
        cases = {name: fixture(f"{name}.ansi")
                 for name in ("permission-bash", "trust", "question-multi", "question-two")}
        for case, screen in cases.items():
            with self.subTest(case=case):
                self.herdr.set_screen("w1:p1", screen)
                dialog = sessions.show_dialog("docs")
                self.assertEqual((dialog["kind"], dialog["options"]), ("other", []))
                self.refused(sessions.answer_dialog, "docs", dialog["fingerprint"], "1",
                             says="open that tab")
        self.assertEqual(self.keys(), [])

    def test_a_session_nobody_adopted_gets_no_key(self):
        shown = sessions.show_dialog("docs")["fingerprint"]
        store.close_assignment(self.aid)
        self.refused(sessions.answer_dialog, "docs", shown, "1", says="open that tab")
        self.assertEqual(self.keys(), [])

    def test_answering_waits_for_the_sessions_typing_lock(self):
        shown = sessions.show_dialog("docs")["fingerprint"]
        other, outcome = self.in_thread(sessions.answer_dialog, "docs", shown, "1")
        with deliver.typing_lock("s1"):
            other.start()
            other.join(0.2)
            self.assertEqual(self.keys(), [])
        other.join(5)
        self.assertEqual((outcome, self.keys()), (["done"], [["w1:p1", "1"]]))

    def test_no_dialog_to_show(self):
        self.herdr.set_screen("w1:p1", EMPTY)
        self.refused(sessions.show_dialog, "docs", says="no dialog")

    def test_bring_owner_focuses_the_session(self):
        sessions.bring_owner("docs")
        self.assertEqual(self.calls("agent", "focus"), [["agent", "focus", "w1:p1"]])
        self.refused(sessions.bring_owner, "nikt", says="no Claude session")


if __name__ == "__main__":
    unittest.main()
