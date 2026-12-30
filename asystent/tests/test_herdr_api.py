from __future__ import annotations

import os
import unittest
from unittest import mock

from helpers import FakeHerdr

import herdr_api
from herdr_api import Events, HerdrError


def agent(pane_id, session=None, name=None, status="idle"):
    found = {"agent": "claude", "pane_id": pane_id, "agent_status": status}
    if session:
        found["agent_session"] = {"value": session}
    if name:
        found["name"] = name
    return found


class FakeCase(unittest.TestCase):
    def setUp(self):
        self.herdr = FakeHerdr()
        self.addCleanup(self.herdr.close)
        patcher = mock.patch.dict(os.environ, self.herdr.env)
        patcher.start()
        self.addCleanup(patcher.stop)


class CallTest(FakeCase):
    def test_error_json_becomes_code(self):
        self.herdr.respond("agent", "list", error="server_unavailable")
        with self.assertRaises(HerdrError) as raised:
            herdr_api.agents()
        self.assertEqual(raised.exception.code, "server_unavailable")

    def test_agent_list_without_a_reply(self):
        self.herdr.respond("agent", "list", text="")
        with self.assertRaises(HerdrError):
            herdr_api.agents()

    def test_output_that_is_not_json(self):
        self.herdr.respond("agent", "list", text="update available\nrun herdr update\n")
        with self.assertRaises(HerdrError) as raised:
            herdr_api.agents()
        self.assertEqual(raised.exception.code, "failed")
        self.assertEqual(str(raised.exception), "failed: update available")

    def test_missing_binary(self):
        os.environ["HERDR_BIN_PATH"] = str(self.herdr.root / "absent")
        with self.assertRaises(HerdrError) as raised:
            herdr_api.agents()
        self.assertEqual(raised.exception.code, "no_herdr")

    def test_agents_and_agent(self):
        found = agent("w1:p1", name="docs")
        self.herdr.set_agents([found])
        self.assertEqual(herdr_api.agents(), [found])
        self.assertEqual(herdr_api.agent("docs"), found)
        self.assertIsNone(herdr_api.agent("gone"))

    def test_screen_is_plain_output(self):
        self.herdr.set_screen("w1:p1", "\x1b[2m❯ zażółć\x1b[0m\n")
        self.assertEqual(herdr_api.screen("w1:p1"), "\x1b[2m❯ zażółć\x1b[0m\n")
        self.assertEqual(
            self.herdr.calls()[-1],
            ["pane", "read", "w1:p1", "--source", "visible", "--format", "ansi"],
        )

    def test_commands(self):
        herdr_api.keys("docs", "1", "enter")
        herdr_api.notify("Tytuł", "Treść")
        herdr_api.focus("docs")
        herdr_api.label("w1:p1", "A1", "testy w toku")
        herdr_api.label("w1:p1", None, None)
        metadata = ["pane", "report-metadata", "w1:p1", "--source", "asystent"]
        self.assertEqual(
            self.herdr.calls(),
            [
                ["agent", "send-keys", "docs", "1", "enter"],
                ["notification", "show", "Tytuł", "--body", "Treść"],
                ["agent", "focus", "docs"],
                metadata + ["--token", "task=A1", "--token", "stage=testy w toku"],
                metadata + ["--clear-token", "task", "--clear-token", "stage"],
            ],
        )


class PromptTest(FakeCase):
    def test_idle_agent_is_waited_for(self):
        text = 'Powiedz "zażółć gęślą jaźń"\ni \'koniec\'  $HOME'
        self.assertEqual(herdr_api.prompt("docs", text, working=False), "started")
        self.assertEqual(
            self.herdr.calls(),
            [["agent", "prompt", "docs", text, "--wait", "--until", "working",
              "--until", "blocked", "--timeout", "8000"]],
        )

    def test_working_agent_is_not_waited_for(self):
        self.assertEqual(herdr_api.prompt("docs", "dalej", working=True), "started")
        self.assertEqual(self.herdr.calls(), [["agent", "prompt", "docs", "dalej"]])

    def test_unsubmitted_and_unobserved(self):
        for code, outcome in (("agent_prompt_stalled", "stalled"), ("timeout", "unconfirmed")):
            self.herdr.respond("agent", "prompt", error=code)
            self.assertEqual(herdr_api.prompt("docs", "x", working=False), outcome)

    def test_other_errors_raise(self):
        self.herdr.respond("agent", "prompt", error="agent_blocked")
        with self.assertRaises(HerdrError):
            herdr_api.prompt("docs", "x", working=False)


class ResolveTest(unittest.TestCase):
    def assignment(self, session_id=None, name="docs", pane_id="w1:p1"):
        return {"session_id": session_id, "agent": name, "pane_id": pane_id}

    def test_session_is_found_in_another_pane(self):
        moved = agent("w2:p9", session="s1")
        self.assertIs(herdr_api.resolve(self.assignment("s1"), [moved]), moved)

    def test_another_session_in_the_old_pane(self):
        stranger = agent("w1:p1", session="s2", name="docs")
        self.assertIsNone(herdr_api.resolve(self.assignment("s1"), [stranger]))

    def test_name_in_stored_pane_while_session_unknown(self):
        fresh = agent("w1:p1", name="docs")
        self.assertIs(herdr_api.resolve(self.assignment(), [fresh]), fresh)
        self.assertIsNone(herdr_api.resolve(self.assignment(pane_id="w1:p2"), [fresh]))

    def test_no_session_and_no_name(self):
        self.assertIsNone(herdr_api.resolve(self.assignment(name="other"), [agent("w1:p1", name="docs")]))
        self.assertIsNone(herdr_api.resolve(self.assignment(name=None), [agent("w1:p1")]))


class EventsTest(FakeCase):
    def test_subscribes_and_returns_pushed_events(self):
        events = Events(["w1:p1"])
        self.addCleanup(events.close)
        self.assertEqual(
            self.herdr.subscriptions,
            [[{"type": "pane.agent_status_changed", "pane_id": "w1:p1"}]
             + [{"type": f"pane.{kind}"} for kind in
                ("created", "agent_detected", "closed", "exited", "moved", "focused")]],
        )
        first = {"event": "pane.agent_status_changed",
                 "data": {"pane_id": "w1:p1", "agent_status": "blocked"}}
        second = {"event": "pane.closed", "data": {"pane_id": "w1:p1"}}
        self.herdr.push_event(first)
        self.herdr.push_event(second)
        self.assertEqual(events.next(1), first)
        self.assertEqual(events.next(0), second)
        self.assertIsNone(events.next(0))
        self.assertIsNone(events.next(0.02))

    def test_lifecycle_events_are_normalised(self):
        events = Events([])
        self.addCleanup(events.close)
        for sent, data, name in (
            ("pane_agent_detected", {"pane_id": "w1:p1"}, "pane.agent_detected"),
            ("pane_created", {"pane": {"pane_id": "w1:p2"}}, "pane.created"),
        ):
            self.herdr.push_event({"event": sent, "data": data})
            received = events.next(1)
            self.assertEqual(received["event"], name)
            self.assertEqual(received["data"]["pane_id"], data.get("pane_id", "w1:p2"))

    def test_unusable_lines_are_skipped(self):
        events = Events([])
        self.addCleanup(events.close)
        for line in (b"not json", b"\xff", b"[1]", b'{"id":"s","result":{}}'):
            self.herdr.push_line(line)
        self.assertIsNone(events.next(0.05))
        self.herdr.push_line(b"junk")
        self.herdr.push_event({"event": "pane_focused", "data": {"pane_id": "w1:p1"}})
        self.assertEqual(events.next(1)["event"], "pane.focused")

    def test_default_socket_follows_xdg_config_home(self):
        (self.herdr.root / "herdr").unlink()
        (self.herdr.root / "herdr").mkdir()
        (self.herdr.root / "herdr" / "herdr.sock").symlink_to(self.herdr.socket_path)
        del os.environ["HERDR_SOCKET_PATH"]
        os.environ["XDG_CONFIG_HOME"] = str(self.herdr.root)
        Events([]).close()
        self.assertEqual(len(self.herdr.subscriptions), 1)

    def test_missing_panes_are_dropped(self):
        self.herdr.missing_panes = {"w9:p1", "w9:p10"}
        events = Events(["w9:p1", "w1:p1", "w9:p10"])
        self.addCleanup(events.close)
        panes = [[s["pane_id"] for s in sent if "pane_id" in s] for sent in self.herdr.subscriptions]
        self.assertEqual(panes, [["w9:p1", "w1:p1", "w9:p10"], ["w1:p1", "w9:p10"], ["w1:p1"]])
        self.herdr.push_event({"event": "pane_focused", "data": {"pane_id": "w1:p1"}})
        self.assertEqual(events.next(1)["event"], "pane.focused")

    def test_closed_socket_raises(self):
        events = Events([])
        self.addCleanup(events.close)
        self.herdr.close_events()
        with self.assertRaises(HerdrError) as raised:
            events.next(1)
        self.assertEqual(raised.exception.code, "events_closed")

    def test_refused_subscription(self):
        self.herdr.subscribe_error = "invalid_request"
        with self.assertRaises(HerdrError) as raised:
            Events(["w9:p9"])
        self.assertEqual(raised.exception.code, "invalid_request")
        self.assertEqual(len(self.herdr.subscriptions), 1)

    def test_no_server(self):
        os.environ["HERDR_SOCKET_PATH"] = str(self.herdr.root / "absent.sock")
        with self.assertRaises(HerdrError) as raised:
            Events([])
        self.assertEqual(raised.exception.code, "events_closed")


if __name__ == "__main__":
    unittest.main()
