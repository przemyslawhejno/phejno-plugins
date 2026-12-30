"""Commands run in-process over the fake herdr; only the launcher and the hooks start processes."""
from __future__ import annotations

import fcntl
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from helpers import SCRIPTS, FakeHerdr, composer_screen

import asystent
import commands
import deliver
import herdr_api
import notifier
import role
import sessions
import store
import waiter

T0 = 1_000_000.0
EMPTY = composer_screen()
DRAFT = composer_screen("mój szkic")
CLAUDE = 4242
NOT_THE_ASSISTANT = "error: this session is not the assistant\n"
OFFER = "/asystent:start"


def agent(pane="w1:p0", session="me", name=None, status="idle", **fields):
    found = {"agent": "claude", "pane_id": pane, "agent_status": status, "focused": False,
             "state_change_seq": 1, **fields}
    if name:
        found["name"] = name
    if session:
        found["agent_session"] = {"value": session}
    return found


ME = agent()


class Case(unittest.TestCase):
    def setUp(self):
        self.herdr = FakeHerdr()
        self.addCleanup(self.herdr.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.project = str(self.tmp / "projekt")
        os.mkdir(self.project)
        self.home = self.tmp / "state"
        self.clock, self.claude, self.notified, self.started = T0, CLAUDE, [], []
        for patcher in (
            mock.patch.dict(os.environ, {
                **self.herdr.env, "ASYSTENT_HOME": str(self.home), "HERDR_ENV": "1",
                "HERDR_PANE_ID": "w1:p0", "CLAUDE_CODE_SESSION_ID": "me"}),
            mock.patch.object(herdr_api, "subprocess", mock.Mock(
                run=self.herdr.run, TimeoutExpired=subprocess.TimeoutExpired)),
            mock.patch.object(store, "now", lambda: self.clock),
            mock.patch.object(deliver, "sleep", lambda _: None),
            mock.patch.object(sessions, "sleep", lambda _: None),
            mock.patch.object(role, "claude_pid", lambda: self.claude),
            mock.patch.object(notifier, "show", lambda *args: self.notified.append(args)),
            mock.patch.object(notifier, "subprocess", mock.Mock(
                Popen=self.spawn, DEVNULL=subprocess.DEVNULL)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.herdr.set_agents([ME])

    def spawn(self, argv, **options):
        self.started.append(argv)
        return mock.Mock()

    def run_cli(self, *argv, pane=None, session=None, stdin=None):
        """(exit code, stdout, stderr); `pane` and `session` make the caller someone else."""
        env = {}
        if pane is not None:
            env["HERDR_PANE_ID"] = pane
        if session is not None:
            env["CLAUDE_CODE_SESSION_ID"] = session
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env), redirect_stdout(out), redirect_stderr(err), \
                mock.patch.object(sys, "stdin", io.StringIO(stdin or "")):
            code = asystent.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def ok(self, *argv, **caller) -> str:
        code, out, err = self.run_cli(*argv, **caller)
        self.assertEqual((code, err), (0, ""), argv)
        return out

    def fails(self, *argv, says="", **caller) -> str:
        code, _, err = self.run_cli(*argv, **caller)
        self.assertEqual(code, 1, argv)
        self.assertRegex(err, r"\Aerror: [^\n]+\n\Z")
        self.assertIn(says, err)
        return err

    def hook(self, command, session="me", pane="w1:p0"):
        return self.run_cli(command, pane=pane, stdin=json.dumps({"session_id": session}))

    def assignment(self, aid="A1") -> dict:
        return store.load()["assignments"][aid]

    def calls(self, *prefix) -> list:
        return [c for c in self.herdr.calls() if c[:len(prefix)] == list(prefix)]

    def file(self, name, text="treść\n") -> str:
        path = self.tmp / name
        path.write_text(text, encoding="utf-8")
        return str(path)

    def worker(self, aid="A1", session="s1", pane="w1:p1", state="working", **fields):
        """An assignment tied to a running session."""
        if aid not in store.load()["assignments"]:
            store.new_assignment("eksport", self.project, "zrób")
        store.update(lambda reg: reg["assignments"][aid].update(
            session_id=session, pane_id=pane, state=state, **fields))
        self.herdr.set_agents([ME, agent(pane, session, "csv")])
        self.herdr.set_screen(pane, EMPTY)


class FullPassTest(Case):
    def test_an_assignment_from_start_to_close(self):
        out = self.ok("start")
        self.assertIn(f"Wrote {self.home}/bin/asystent\n", out)
        self.assertIn("asystent:asystent", out)
        self.assertEqual(self.ok("new", "--title", "eksport CSV", "--project", self.project,
                                 "--words", "zrób eksport", "--tech-lead"), "A1\n")
        self.ok("approve", "A1", "--words", "tak", "--covers", "eksport CSV")
        self.assertEqual(store.messages("A1"), [])
        self.ok("brief", "A1", "--file", self.file("brief.md", "# Brief\nzrób\n"))
        self.herdr.set_screen("w9:p1", EMPTY)
        out = self.ok("open", "A1", "--name", "csv", "--workspace", "atlas")
        self.assertIn("w9:p1", out)
        self.assertIn("message A1/1 typed", out)
        typed = self.calls("agent", "prompt")[0][3]
        self.assertTrue(typed.startswith("/tech-lead:run --auto [asystent A1/1] Read "), typed)

        worker = {"pane": "w9:p1", "session": "session-csv"}
        self.ok("report", "A1", "received", "czytam", "--message", "1", **worker)
        self.ok("report", "A1", "question", "średnik czy przecinek?", **worker)
        self.assertEqual(self.calls("pane", "report-metadata")[-1][2:], [
            "w9:p1", "--source", "asystent", "--token", "task=A1 eksport CSV",
            "--token", "stage=czeka"])
        out = self.ok("send", "A1", "--text", "średnik", "--answers", "2")
        self.assertIn("message A1/2 typed", out)
        self.assertEqual(store.open_questions("A1"), [])
        log = self.file("test.log")
        self.ok("report", "A1", "done", "gotowe", "--file", log, **worker)
        self.assertEqual(self.assignment()["last_report"]["file"], log)

        store.mark_woken([2, 3], T0)
        self.ok("ack", "3")
        self.assertEqual(store.unacked(), [])
        self.ok("close", "A1")
        self.assertEqual(self.assignment()["state"], "closed")
        self.assertEqual(self.calls("pane", "report-metadata")[-1][2:], [
            "w9:p1", "--source", "asystent", "--clear-token", "task", "--clear-token", "stage"])


class GateTest(Case):
    ASSISTANT_ONLY = (
        ("new", "--title", "t", "--project", "/p", "--words", "w"),
        ("approve", "A1", "--words", "tak", "--covers", "to"),
        ("brief", "A1", "--file", "/dev/null"),
        ("open", "A1", "--name", "csv", "--workspace", "atlas"),
        ("adopt", "w1:p1", "--title", "t"),
        ("rebind", "A1", "w1:p1"),
        ("send", "A1", "--text", "x"),
        ("note", "A1", "decision", "x"),
        ("ack", "1"),
        ("close", "A1"),
        ("dialog", "w1:p1"),
        ("answer", "w1:p1", "--fingerprint", "f", "--key", "1", "--owner-words", "tak"),
        ("notify", "A1", "x"),
    )

    def test_every_assistant_command_is_refused_to_another_session(self):
        self.ok("start")
        self.worker(state="draft")
        before = store.load()
        for argv in self.ASSISTANT_ONLY:
            with self.subTest(argv[0]):
                self.assertEqual(self.fails(*argv, pane="w1:p1", session="s1"),
                                 NOT_THE_ASSISTANT)
        self.assertEqual(store.load(), before)
        self.assertEqual((store.unacked(), self.notified), ([], []))

    def test_one_session_id_that_does_not_fit_is_enough_to_refuse(self):
        self.ok("start")
        note = ("note", "A1", "order", "x")
        self.worker()
        cases = {
            # a `claude -p` in the assistant's pane: herdr shows the pane's session, not it
            "another id in the same pane": {"session": "nested"},
            "another pane's session under the same id": {"pane": "w1:p1"},
        }
        for case, caller in cases.items():
            with self.subTest(case):
                self.assertEqual(self.fails(*note, **caller), NOT_THE_ASSISTANT)
        for case, env in (("another herdr", {"HERDR_SOCKET_PATH": "/tmp/inny.sock"}),
                          ("outside herdr", {"HERDR_ENV": ""})):
            with self.subTest(case), mock.patch.dict(os.environ, env):
                self.assertEqual(self.fails(*note), NOT_THE_ASSISTANT)
        # only one of the two is there
        self.ok(*note, session="")
        self.ok(*note, pane="")


class StartTest(Case):
    def test_it_registers_the_session_and_lists_what_is_not_adopted(self):
        self.herdr.set_agents([ME, agent("w1:p3", "s3", "docs", "working"),
                               agent("w1:p4", "s4", agent="codex")])
        out = self.ok("start")
        self.assertEqual(store.load()["assistant"], {
            "session_id": "me", "socket": self.herdr.socket_path, "pane_id": "w1:p0",
            "claude_pid": CLAUDE, "claude_start": None, "started": T0})
        self.assertTrue(out.endswith(
            "Sessions not adopted (watched only, nothing is typed into them):\n"
            "- docs (pane w1:p3, working)\n"), out)
        self.assertEqual(self.started, [[sys.executable, str(Path(SCRIPTS) / "asystent.py"),
                                         "notifier"]])

    def test_a_second_session_is_read_only_while_the_assistant_lives(self):
        self.ok("start")
        self.herdr.set_agents([ME, agent("w1:p2", "other")])
        second = {"pane": "w1:p2", "session": "other"}
        self.fails("start", says="read-only", **second)
        self.assertEqual(store.load()["assistant"]["session_id"], "me")
        with mock.patch.dict(os.environ, {"HERDR_SOCKET_PATH": "/tmp/inny.sock"}):
            self.fails("start", says="read-only", **second)
        # the assistant again, in a new pane: it simply registers once more
        self.herdr.set_agents([agent("w2:p1")])
        self.ok("start", pane="w2:p1")
        self.assertEqual(store.load()["assistant"]["pane_id"], "w2:p1")

    def test_a_gone_assistant_is_taken_over_whatever_runs_in_its_pane(self):
        self.ok("start")
        self.herdr.set_agents([agent("w1:p0", "stranger"), agent("w1:p2", "other")])
        self.ok("start", pane="w1:p2", session="other")
        self.assertEqual(store.load()["assistant"]["session_id"], "other")
        self.assertEqual(self.fails("ack", "0"), NOT_THE_ASSISTANT)

    def test_only_a_herdr_pane_with_one_session_id_can_become_the_assistant(self):
        self.fails("start", says="session id", session="nested")
        self.fails("start", says="session id", pane="w7:p7", session="")
        with mock.patch.dict(os.environ, {"HERDR_ENV": ""}):
            self.fails("start", says="herdr")
        self.assertFalse(self.home.exists())


class LauncherTest(Case):
    def install(self, version) -> Path:
        scripts = self.tmp / "plugin" / version / "scripts"
        shutil.copytree(SCRIPTS, scripts, ignore=shutil.ignore_patterns("__pycache__"))
        with mock.patch.object(role, "SCRIPT", scripts / "asystent.py"):
            self.ok("start")
        return scripts.parent

    def launch(self, *argv):
        env = {k: v for k, v in os.environ.items() if k != "ASYSTENT_HOME"}
        return subprocess.run([str(self.home / "bin" / "asystent"), *argv], env=env,
                              capture_output=True, text=True)

    def test_it_follows_the_plugin_to_its_new_folder_at_the_next_start(self):
        old = self.install("0.1.0")
        store.new_assignment("eksport", self.project, "zrób")
        done = self.launch("show", "A1")
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        self.assertIn("eksport", done.stdout)
        shutil.rmtree(old)
        self.install("0.2.0")
        self.assertEqual(self.launch("show", "A1").stdout, done.stdout)


class CommandTest(Case):
    def setUp(self):
        super().setUp()
        self.ok("start")

    def approved(self) -> str:
        aid = store.new_assignment("eksport", self.project, "zrób")
        store.approve(aid, "tak", "eksport")
        return aid

    def test_nothing_is_recorded_for_a_closed_assignment(self):
        aid = self.approved()
        store.close_assignment(aid)
        before = store.load()
        for argv in (("approve", aid, "--words", "tak", "--covers", "to"),
                     ("brief", aid, "--file", self.file("b.md")),
                     ("send", aid, "--text", "x")):
            with self.subTest(argv[0]):
                self.fails(*argv, says="closed")
        self.assertEqual(store.load(), before)

    def test_an_approval_is_typed_to_a_running_or_adopted_session_only(self):
        self.worker()
        out = self.ok("approve", "A1", "--words", "wydawaj", "--covers", "wydanie")
        self.assertIn("message A1/1 typed", out)
        self.assertIn('"wydawaj"', self.calls("agent", "prompt")[0][3])
        store.new_assignment("nowe", self.project, "zrób")
        self.ok("approve", "A2", "--words", "tak", "--covers", "to")
        self.assertEqual(store.messages("A2"), [])

    def test_what_is_said_about_a_held_message_follows_its_state(self):
        self.worker()
        self.herdr.set_screen("w1:p1", DRAFT)
        out = self.ok("send", "A1", "--text", "pierwsza")
        self.assertIn("message A1/1 is not typed (held: draft); it stays queued "
                      "and will be retried", out)
        self.herdr.set_screen("w1:p1", EMPTY, EMPTY, EMPTY, DRAFT)
        self.herdr.respond("agent", "prompt", error="timeout")
        # the older message goes first, and typing it began
        out = self.ok("send", "A1", "--text", "druga")
        self.assertIn("message A1/1 is held (draft) after typing began: it will NOT be "
                      "retried; look at the session's tab", out)
        self.assertIn("message A1/2 is queued behind it", out)

    def test_open_still_says_what_happened_when_the_waiter_typed_the_brief_first(self):
        aid = self.approved()
        store.add_message(aid, "brief", "treść")

        def opened(*args):
            store.set_message(aid, 1, state="sent")
            return {"pane_id": "w9:p1", "status": "idle"}

        with mock.patch.object(sessions, "open_session", opened):
            out = self.ok("open", aid, "--name", "csv", "--workspace", "atlas")
        self.assertIn("message A1/1 typed", out)

    def test_send_takes_a_file_and_refuses_a_question_that_is_not_open(self):
        self.worker()
        store.add_event("A1", "question", "który?")
        self.fails("send", "A1", "--text", "ten", "--answers", "9", says="question")
        self.assertEqual(store.messages("A1"), [])
        self.ok("send", "A1", "--file", self.file("odp.md", "ten drugi\n"), "--answers", "1")
        [message] = store.messages("A1")
        self.assertEqual(Path(message["path"]).read_text(encoding="utf-8"), "ten drugi\n")
        self.fails("send", "A1", "--text", "  ", says="empty")

    def test_adopt_takes_the_project_from_the_pane_and_rebind_keeps_to_it(self):
        self.herdr.set_agents([ME, agent("w1:p2", "s2", "docs")])
        self.herdr.set_pane("w1:p2", tab_id="w1:t2", cwd=self.project)
        self.herdr.set_screen("w1:p2", EMPTY)
        out = self.ok("adopt", "docs", "--title", "stare")
        self.assertIn("A1\n", out)
        self.assertIn("message A1/1 typed", out)
        self.assertEqual((self.assignment()["project"], self.assignment()["adopted"]),
                         (self.project, True))
        self.herdr.set_agents([ME, agent("w1:p2", "s2-after", "docs")])
        self.ok("rebind", "A1", "w1:p2")
        self.assertEqual(self.assignment()["session_id"], "s2-after")
        self.fails("adopt", "nikt", "--title", "x", says="no Claude session")
        self.assertEqual([a["state"] for a in store.load()["assignments"].values()
                          if a["title"] == "x"], ["closed"])

    def test_show_prints_the_assignment_in_full(self):
        self.worker()
        self.ok("approve", "A1", "--words", "tak,\nwydawaj", "--covers", "wydanie")
        store.add_event("A1", "question", "który format?")
        self.ok("note", "A1", "decision", "średnik")
        out = self.ok("show", "A1", pane="w1:p1", session="s1")
        for part in ("A1 eksport", self.project, "zrób", "tak,\n", "wydawaj", "(covers: wydanie)",
                     "question 1 (open): który format?", "decision: średnik",
                     "1 approval (sent): "):
            self.assertIn(part, out)
        self.fails("show", "A9", says="unknown assignment")

    def test_dialog_prints_every_option_with_its_description_and_answer_keeps_the_words(self):
        self.worker()
        shown = {"kind": "question", "header": "Wydruk", "question": "Drukować?",
                 "fingerprint": "abc123", "options": [
                     {"key": "1", "label": "Tak", "description": "linią przerywaną"},
                     {"key": "2", "label": "Nie", "description": ""}]}
        with mock.patch.object(sessions, "show_dialog", return_value=shown):
            out = self.ok("dialog", "csv")
        for part in ("Wydruk", "Drukować?", "1. Tak", "linią przerywaną", "2. Nie", "abc123"):
            self.assertIn(part, out)
        with mock.patch.object(sessions, "show_dialog",
                               return_value={**shown, "kind": "other", "options": []}):
            self.assertIn("focus csv", self.ok("dialog", "csv"))
        with mock.patch.object(sessions, "answer_dialog") as press:
            self.ok("answer", "csv", "--fingerprint", "abc123", "--key", "2",
                    "--owner-words", "nie drukuj")
        press.assert_called_once_with("csv", "abc123", "2", "nie drukuj")
        self.fails("answer", "csv", "--fingerprint", "abc123", "--key", "2",
                   says="--owner-words")

    def test_notify_opens_the_assistant_and_focus_goes_where_asked(self):
        self.worker()
        self.ok("notify", "A1", "Wydane 1.2")
        self.assertEqual(self.notified,
                         [("Asystent: A1 eksport", "Wydane 1.2", "me", "notify A1")])
        self.ok("focus", "csv")
        self.ok("focus", "--assistant", pane="w1:p1", session="s1")
        self.assertEqual(self.calls("agent", "focus"),
                         [["agent", "focus", "w1:p1"], ["agent", "focus", "w1:p0"]])
        self.herdr.set_agents([])
        self.fails("focus", "--assistant", says="no assistant")

    def test_table_machine_and_a_table_that_keeps_following(self):
        self.worker()
        self.assertIn("Zlecenie", self.ok("table"))
        self.assertIn("Pracujące sesje: ", self.ok("machine"))
        waits = []

        def wait(seconds):
            waits.append(seconds)
            if len(waits) == 2:
                raise KeyboardInterrupt
            self.herdr.respond("agent", "list", error="server_gone")

        with mock.patch.object(commands, "sleep", wait):
            out = self.ok("table", "--follow")
        self.assertEqual(len(waits), 2)
        self.assertIn("Zlecenie", out)
        self.assertIn("error: server_gone", out)

    def test_every_failure_is_one_error_line(self):
        self.fails("close", "A9", says="unknown assignment: A9")
        self.fails("nothing", says="nothing")
        self.fails("new", "--title", "t", says="--project")
        self.worker()
        self.fails("brief", "A1", "--file", str(self.tmp / "nie ma"), says="nie ma")
        self.herdr.respond("agent", "focus", error="agent_not_found")
        self.fails("focus", "csv", says="agent_not_found")
        with mock.patch.object(commands.view, "machine", side_effect=KeyError("x")):
            self.fails("machine", says="KeyError")


class ReportTest(Case):
    def setUp(self):
        super().setUp()
        self.ok("start")
        self.worker()
        self.from_worker = {"pane": "w1:p1", "session": "s1"}
        store.update(lambda reg: reg.update(watcher={"pid": 1, "beat": T0}))

    def report(self, *argv, **caller):
        return self.ok("report", "A1", *argv, **{**self.from_worker, **caller})

    def last(self) -> dict:
        return store.unacked()[-1]

    def test_a_report_from_another_pane_is_recorded_and_marked(self):
        self.report("progress", "fala 1")
        self.assertEqual((self.last()["text"], self.assignment()["stage"]), ("fala 1", "fala 1"))
        labels = len(self.calls("pane", "report-metadata"))
        self.assertIn("unexpected pane", self.report("progress", "fala 2", pane="w5:p5",
                                                     session="x"))
        self.assertEqual((self.last()["text"], self.last()["pane"]),
                         ("(unexpected pane w5:p5) fala 2", "w5:p5"))
        self.assertEqual(len(self.calls("pane", "report-metadata")), labels)
        # the same session, moved: it is still the assignment's
        self.assertNotIn("unexpected", self.report("progress", "fala 3", pane="w3:p1"))
        self.assertEqual(self.calls("pane", "report-metadata")[-1][2], "w3:p1")

    def test_done_needs_something_to_check(self):
        for case in (("gotowe",), ("poprawka 12345 w main",), ("gotowe", "--tag", " "),
                     ("gotowe", "--file", str(self.tmp / "brak.log"))):
            with self.subTest(case):
                self.fails("report", "A1", "done", *case, **self.from_worker)
        self.assertEqual(store.unacked(), [])
        for case in (("zrobione w 1a2b3c4",), ("v2 gotowe", "--tag", "v2.0.0"),
                     ("gotowe", "--file", self.file("test.log"))):
            with self.subTest(case):
                self.report("done", *case)
        self.assertIn("(tag: v2.0.0)", store.unacked()[1]["text"])

    def test_received_marks_exactly_that_message(self):
        for text in ("a", "b", "c"):
            store.add_message("A1", "message", text)
        for n in (1, 2):
            store.set_message("A1", n, state="sent")
        self.report("received", "mam", "--message", "2")
        self.assertEqual([m["state"] for m in store.messages("A1")], ["sent", "received", "queued"])
        for case in (("received", "x", "--message", "3"), ("received", "x", "--message", "9"),
                     ("progress", "x", "--message", "1")):
            with self.subTest(case):
                self.fails("report", "A1", *case, **self.from_worker)
        self.assertEqual(len(store.unacked()), 1)

    def test_nobody_watching_is_told_once_in_ten_minutes_and_only_an_idle_owner(self):
        self.report("progress", "watched")
        store.update(lambda reg: reg.update(watcher=None))
        self.herdr.set_agents([agent(status="working"), agent("w1:p1", "s1")])
        self.report("progress", "the assistant is at work")
        self.assertEqual(self.notified, [])
        self.herdr.set_agents([ME, agent("w1:p1", "s1")])
        for seconds in (0, 599, 600):
            self.clock = T0 + seconds
            self.report("question", "który?")
        self.assertEqual([args[2:] for args in self.notified], [("me", "report"), ("me", "report")])
        self.assertIn("A1", self.notified[0][1])
        self.assertEqual(len(store.unacked()), 5)


class HookTest(Case):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(waiter, "wait", self.wait)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.armed = []

    def wait(self, session_id):
        self.armed.append(session_id)
        return 2, "asystent: coś się stało"

    def assistant(self) -> dict:
        return store.load()["assistant"]

    def test_the_waiters_answer_is_the_hooks(self):
        self.ok("start")
        self.started.clear()
        self.assertEqual(self.hook("hook-arm"), (2, "", "asystent: coś się stało\n"))
        self.assertEqual(self.armed, ["me"])
        self.assertEqual([argv[-1] for argv in self.started], ["notifier"])
        with open(self.home / "notifier.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.hook("hook-arm")
        self.assertEqual(len(self.started), 1)
        with mock.patch.object(waiter, "wait", lambda _: (0, "")):
            self.assertEqual(self.hook("hook-arm"), (0, "", ""))

    def test_the_session_is_followed_to_another_pane_and_process(self):
        self.ok("start")
        self.claude = 5000
        (self.home / "bin" / "asystent").unlink()  # as if an update had left it behind
        code, out, _ = self.hook("hook-session-start", pane="w4:p4")
        self.assertEqual(code, 0)
        self.assertIn("asystent:asystent", out)
        self.assertIn(str(self.home), out)
        self.assertEqual((self.assistant()["pane_id"], self.assistant()["claude_pid"]),
                         ("w4:p4", 5000))
        self.assertTrue((self.home / "bin" / "asystent").is_file())

    def test_after_clear_the_new_session_id_takes_over_in_either_hook_order(self):
        orders = (("hook-arm", "hook-session-start"), ("hook-session-start", "hook-arm"))
        for n, order in enumerate(orders):
            with self.subTest(order[0]):
                self.herdr.set_agents([agent(session=f"old{n}")])
                self.ok("start", session=f"old{n}")
                self.armed.clear()
                for command in order:
                    code, out, _ = self.hook(command, session=f"new{n}")
                    if command == "hook-session-start":
                        self.assertIn("asystent:asystent", out)
                        self.assertNotIn(OFFER, out)
                    else:
                        self.assertEqual(code, 2)
                self.assertEqual((self.armed, self.assistant()["session_id"]),
                                 ([f"new{n}"], f"new{n}"))
                store.update(lambda reg: reg.update(assistant=None))

    def test_the_digest_still_comes_when_herdr_does_not_answer(self):
        self.ok("start")
        store.new_assignment("eksport", self.project, "zrób")
        self.herdr.respond("agent", "list", error="server_gone")
        code, out, err = self.hook("hook-session-start")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("herdr did not answer", out)
        self.assertIn("eksport", out)

    def test_a_process_that_only_reuses_the_number_gets_nothing(self):
        with mock.patch.object(role, "started", lambda pid: 100):
            self.ok("start")
        before = self.assistant()
        with mock.patch.object(role, "started", lambda pid: 200):
            self.assertEqual(self.hook("hook-arm", session="later"), (0, "", ""))
        self.assertEqual((self.armed, self.assistant()), ([], before))


class HookProcessTest(Case):
    """What runs in every Claude session on the machine, as it is run."""

    def setUp(self):
        super().setUp()
        self.env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
        self.register = {
            "session_id": "me", "socket": self.herdr.socket_path, "pane_id": "w1:p0",
            "claude_pid": 999999999, "claude_start": None, "started": T0}

    def start_hook(self, command, session="other", stdin=None, **env):
        script = str(Path(SCRIPTS) / "asystent.py")
        done = subprocess.run(
            [sys.executable, script, command], env={**self.env, **env}, capture_output=True,
            text=True, input=json.dumps({"session_id": session}) if stdin is None else stdin)
        return done.returncode, done.stdout, done.stderr

    def registered(self):
        store.update(lambda reg: reg.update(assistant=self.register))
        return sorted((p.name, p.stat().st_mtime_ns) for p in self.home.iterdir())

    def test_without_an_assistant_nothing_happens_and_nothing_is_created(self):
        for case, env in (("outside herdr", {"HERDR_ENV": ""}), ("in herdr", {})):
            for command in ("hook-arm", "hook-session-start"):
                with self.subTest(case=case, command=command):
                    self.assertEqual(self.start_hook(command, **env), (0, "", ""))
        self.assertFalse(self.home.exists())
        self.assertEqual(self.herdr.calls(), [])

    def test_another_session_gets_nothing_and_changes_nothing(self):
        before = self.registered()
        cases = {
            "outside herdr": {"HERDR_ENV": "", "session": "me"},
            "another herdr": {"HERDR_SOCKET_PATH": "/tmp/inny.sock", "session": "me"},
            "another pane": {"HERDR_PANE_ID": "w1:p1"},
            "no hook input": {"stdin": "nie json"},
            "no session id": {"stdin": "{}"},
        }
        for case, how in cases.items():
            for command in ("hook-arm", "hook-session-start"):
                with self.subTest(case=case, command=command):
                    self.assertEqual(self.start_hook(command, **how), (0, "", ""))
        self.assertEqual(self.start_hook("hook-arm"), (0, "", ""))  # in the assistant's pane
        self.assertEqual(sorted((p.name, p.stat().st_mtime_ns) for p in self.home.iterdir()),
                         before)
        self.assertEqual(self.herdr.calls(), [])

    def test_another_session_in_the_assistants_pane_is_offered_the_role_and_not_given_it(self):
        self.registered()
        code, out, err = self.start_hook("hook-session-start")
        self.assertEqual((code, err, len(out.splitlines())), (0, "", 1))
        self.assertIn(OFFER, out)
        self.assertEqual(store.load()["assistant"], self.register)

    def test_a_broken_register_disturbs_nobody(self):
        self.registered()
        (self.home / "register.json").write_text("{", encoding="utf-8")
        for command in ("hook-arm", "hook-session-start"):
            self.assertEqual(self.start_hook(command), (0, "", ""))

    def test_a_session_that_is_not_the_assistant_imports_little(self):
        self.registered()
        script = str(Path(SCRIPTS) / "asystent.py")
        heavy = {"commands", "waiter", "sessions", "view", "deliver", "composer", "notifier"}
        for case, env, unwanted in (("outside herdr", {"HERDR_ENV": ""}, {"argparse", "store"}),
                                    ("in herdr", {}, {"argparse"})):
            with self.subTest(case):
                done = subprocess.run(
                    [sys.executable, "-X", "importtime", script, "hook-arm"],
                    env={**self.env, **env}, input='{"session_id": "other"}',
                    capture_output=True, text=True)
                imported = {line.rsplit("|", 1)[1].strip() for line in done.stderr.splitlines()}
                self.assertIn("site", imported)
                self.assertEqual(imported & (heavy | unwanted), set())

    def test_the_assistants_session_gets_the_digest(self):
        self.registered()
        code, out, err = self.start_hook("hook-session-start", session="me")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("asystent:asystent", out)


if __name__ == "__main__":
    unittest.main()
