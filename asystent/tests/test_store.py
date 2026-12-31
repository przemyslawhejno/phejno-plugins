from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock


from helpers import SCRIPTS, Case

import store

ADD_25 = """
import sys
sys.path.insert(0, sys.argv[1])
import store
for i in range(25):
    store.add_event("A1", "progress", f"{sys.argv[2]}-{i}")
"""


class StoreTest(Case):
    def setUp(self):
        self.home = self.temp_dir() / "state"
        self.patch(mock.patch.dict(os.environ, {"ASYSTENT_HOME": str(self.home)}))
        self.clock = 1_000_000.0
        self.patch(mock.patch.object(store, "now", lambda: self.clock))

    def new(self) -> str:
        return store.new_assignment("Tytuł", "/repo", "zrób to")

    def seqs(self) -> list:
        return [e["seq"] for e in store.unacked()]


class RegisterTest(StoreTest):
    def test_reading_creates_nothing(self):
        self.assertEqual([], store.unacked())
        reg = store.load()
        self.assertEqual((None, {}, None),
                         (reg["assistant"], reg["assignments"], reg["watcher"]))
        self.assertNotIn("schema", reg)
        self.assertFalse(self.home.exists())

    def test_ids_are_sequential_and_survive_reload(self):
        self.assertEqual(["A1", "A2"], [self.new(), self.new()])
        self.assertEqual({
            "title": "Tytuł", "project": "/repo", "words": "zrób to", "state": "draft",
            "agent": None, "session_id": None, "pane_id": None, "adopted": False,
            "use_tech_lead": False, "approvals": [], "questions": [], "notes": [],
            "messages": [], "stage": "", "waits_for": "", "created": self.clock,
            "last_report": None,
        }, self.assignment("A2"))

    def test_directories_are_private(self):
        self.new()
        store.add_message("A1", "message", "treść")
        for path in (self.home, store.assignment_dir("A1")):
            self.assertEqual(0o700, stat.S_IMODE(path.stat().st_mode), path)

    def test_default_state_directory(self):
        with mock.patch.dict(os.environ, {"HOME": "/h"}):
            del os.environ["ASYSTENT_HOME"]
            self.assertEqual(Path("/h/.local/state/asystent"), store.state_dir())

    def test_failed_update_changes_nothing(self):
        self.new()

        def fail(reg):
            reg["assignments"].clear()
            raise RuntimeError

        with self.assertRaises(RuntimeError):
            store.update(fail)
        self.assertIn("A1", store.load()["assignments"])

    def test_blank_approval_leaves_draft(self):
        self.new()
        for words, covers in ((" \n", "all"), ("tak", " \n")):
            with self.subTest(words=words, covers=covers), self.assertRaises(store.StoreError):
                store.approve("A1", words, covers)
        self.assertEqual("draft", self.assignment()["state"])
        self.assertEqual([], self.assignment()["approvals"])

    def test_approval_is_recorded_and_only_a_draft_changes_state(self):
        self.new()
        store.approve("A1", "zatwierdzam", "wydanie")
        approval = self.assignment()["approvals"][0]
        self.assertEqual(("zatwierdzam", time.strftime("%Y-%m-%d", time.localtime(self.clock)), "wydanie"),
                         (approval["words"], approval["date"], approval["covers"]))
        self.assertEqual("approved", self.assignment()["state"])
        store.add_event("A1", "progress", "kod")
        store.approve("A1", "tak", "merge")
        self.assertEqual("working", self.assignment()["state"])

    def test_notes(self):
        self.new()
        store.note("A1", "decision", "biorę wariant A")
        store.note("A1", "order", "najpierw A1")
        self.assertEqual(["decision", "order"], [n["kind"] for n in self.assignment()["notes"]])

    def test_messages(self):
        self.new()
        store.approve("A1", "tak", "wymagania")
        first = store.add_message("A1", "brief", "zażółć")
        second = store.add_message("A1", "message", "dalej")
        self.assertEqual((1, "brief", "queued", self.clock),
                         (first["n"], first["kind"], first["state"], first["queued_at"]))
        self.assertEqual(store.assignment_dir("A1"), Path(first["path"]).parent)
        launcher = store.state_dir().absolute() / "bin" / "asystent"
        ack = (f"Acknowledge this message first: `{launcher} report A1 received '<one line>' "
               "--message 2`\n")
        self.assertEqual(f"dalej\n\n{ack}", Path(second["path"]).read_text(encoding="utf-8"))

        self.assertNotEqual(first["path"], second["path"])
        store.set_message("A1", 2, state="sent", sent_at=5)
        self.assertEqual(["queued", "sent"], [m["state"] for m in store.messages("A1")])
        self.assertEqual(5, store.messages("A1")[1]["sent_at"])
        adoption = store.add_message("A1", "adoption", "zasady")  # it says how by itself
        self.assertEqual("zasady\n", Path(adoption["path"]).read_text(encoding="utf-8"))

    def test_brief_and_approval_messages_keep_the_approval_in_force(self):
        self.new()
        for kind in ("brief", "approval"):
            with self.subTest(kind=kind), self.assertRaises(store.StoreError):
                store.add_message("A1", kind, "x")
        self.assertEqual([], store.messages("A1"))
        self.assertFalse(store.assignment_dir("A1").exists())
        store.approve("A1", "tak", "wymagania")
        store.add_message("A1", "brief", "x")
        store.approve("A1", "wydawaj", "wydanie")
        store.add_message("A1", "approval", "x")
        store.add_message("A1", "message", "x")
        first, second = self.assignment()["approvals"]
        self.assertEqual([first, second, None],
                         [m.get("approval") for m in store.messages("A1")])

    def test_the_file_of_a_brief_or_approval_ends_with_the_whole_approval(self):
        self.new()
        words = "tak " + "x" * 1000 + '\nale "nie wydawaj" beze mnie'
        store.approve("A1", words, "wymagania 1-3")
        date = self.assignment()["approvals"][0]["date"]
        for kind in ("brief", "approval"):
            with self.subTest(kind=kind):
                path = store.add_message("A1", kind, "zażółć\n")["path"]
                text = Path(path).read_text(encoding="utf-8")
                before, approval = text.split("\n\n## Owner's approval, relayed by the assistant\n")
                self.assertRegex(before, r"\Azażółć\n\nAcknowledge this message first: .* report A1 "
                                         r"received '<one line>' --message \d`\Z")
                self.assertEqual(
                    "\n"
                    f"Date: {date}\nCovers: wymagania 1-3\nWords:\n\n{words}\n", approval)

    def test_only_a_queued_message_can_be_taken_back(self):
        self.new()
        store.add_message("A1", "message", "a")
        store.add_message("A1", "message", "b")
        store.set_message("A1", 2, state="sending")
        store.drop_message("A1", 1)
        for n in (1, 2, 3):
            with self.subTest(n=n), self.assertRaises(store.StoreError):
                store.drop_message("A1", n)
        self.assertEqual(["dropped", "sending"], [m["state"] for m in store.messages("A1")])

    def test_close_drops_the_queued_messages(self):
        self.new()
        for text in ("a", "b", "c"):
            store.add_message("A1", "message", text)
        store.set_message("A1", 1, state="sent")
        store.set_message("A1", 2, state="sending")
        store.close_assignment("A1")
        self.assertEqual("closed", self.assignment()["state"])
        self.assertEqual(["sent", "sending", "dropped"], [m["state"] for m in store.messages("A1")])

    def test_a_closed_assignment_takes_no_message(self):
        self.new()
        store.approve("A1", "tak", "wymagania")
        store.close_assignment("A1")
        for kind in store.MESSAGE_KINDS:
            with self.subTest(kind=kind):
                with self.assertRaisesRegex(store.StoreError, "^A1 is closed$"):
                    store.add_message("A1", kind, "x")
        self.assertEqual([], store.messages("A1"))
        self.assertFalse(store.assignment_dir("A1").exists())

    def test_unknown_kind_or_id_raises(self):
        self.new()
        calls = [
            lambda: store.add_event("A1", "finished", "x"),
            lambda: store.add_event("A9", "progress", "x"),
            lambda: store.add_event("A9", "quiet", "x"),
            lambda: store.add_event(None, "done", "x"),
            lambda: store.approve("A9", "tak", "all"),
            lambda: store.close_assignment("A9"),
            lambda: store.drop_message("A9", 1),
            lambda: store.note("A1", "idea", "x"),
            lambda: store.note("A9", "order", "x"),
            lambda: store.add_message("A1", "doorbell", "x"),
            lambda: store.add_message("A9", "brief", "x"),
            lambda: store.messages("A9"),
            lambda: store.set_message("A1", 1, state="sent"),
            lambda: store.open_questions("A9"),
            lambda: store.answer_question("A1", 1),
        ]
        for i, call in enumerate(calls):
            with self.subTest(i), self.assertRaises(store.StoreError):
                call()
        self.assertEqual([], store.unacked())


class EventTest(StoreTest):
    def setUp(self):
        super().setUp()
        self.new()

    def test_parallel_writers_get_one_sequence(self):
        procs = [subprocess.Popen([sys.executable, "-c", ADD_25, SCRIPTS, str(p)])
                 for p in range(4)]
        self.assertEqual([0] * 4, [p.wait(timeout=60) for p in procs])
        lines = (self.home / "events.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(100, len(lines))
        self.assertEqual(list(range(1, 101)), self.seqs())

    def test_event_fields(self):
        store.add_event("A1", "done", "gotowe", file="/r.md", pane="p1", key="k")
        self.assertEqual([{
            "seq": 1, "time": self.clock, "aid": "A1", "kind": "done", "text": "gotowe",
            "file": "/r.md", "pane": "p1", "key": "k", "woken_at": None,
        }], store.unacked())

    def test_ack_takes_only_woken_events_up_to_the_sequence(self):
        for text in "abc":
            store.add_event("A1", "done", text)
        store.mark_woken([1, 2, 3], 50.0)
        store.add_event("A1", "failed", "after the wake")
        store.ack(2)
        self.assertEqual([3, 4], self.seqs())
        self.assertEqual([50.0, None], [e["woken_at"] for e in store.unacked()])
        store.ack(4)
        self.assertEqual([4], self.seqs())

    def test_ack_takes_events_that_never_wake(self):
        for kind in ("received", "progress", "paused"):
            store.add_event("A1", kind, "x")
        store.add_event(None, "pane_blocked", "x", pane="p2")
        store.ack(4)
        self.assertEqual([4], self.seqs())

    def test_same_key_is_one_event_also_after_ack(self):
        first = store.add_event("A1", "question", "który?", key="q")
        self.assertEqual(first, store.add_event("A1", "question", "który?", key="q"))
        self.assertEqual([1], self.seqs())
        self.assertEqual(1, len(store.open_questions("A1")))
        store.mark_woken([1], 1.0)
        store.ack(1)
        self.assertEqual(first, store.add_event("A1", "question", "który?", key="q"))
        self.assertEqual([], store.unacked())

    def test_question_stays_open_until_answered(self):
        seq = store.add_event("A1", "question", "który wariant?")
        store.add_event("A1", "progress", "robię resztę")
        self.assertEqual([{"seq": seq, "text": "który wariant?", "answered_at": None}],
                         store.open_questions("A1"))
        store.answer_question("A1", seq)
        self.assertEqual([], store.open_questions("A1"))
        self.assertEqual(self.clock, self.assignment()["questions"][0]["answered_at"])

    def test_reports_set_state(self):
        for kind, state in (("received", "working"), ("question", "waiting"),
                            ("progress", "working"), ("blocked", "waiting"),
                            ("paused", "waiting"), ("done", "done"), ("failed", "failed")):
            with self.subTest(kind):
                seq = store.add_event("A1", kind, "tekst", file="/f")
                self.assertEqual(state, self.assignment()["state"])
                self.assertEqual(
                    {"seq": seq, "time": self.clock, "kind": kind, "text": "tekst", "file": "/f"},
                    self.assignment()["last_report"])

    def test_stage_and_waits_for(self):
        store.add_event("A1", "progress", "testy")
        store.add_event("A1", "paused", "na CI")
        self.assertEqual(("testy", "na CI"),
                         (self.assignment()["stage"], self.assignment()["waits_for"]))
        store.add_event("A1", "progress", "merge")
        self.assertEqual(("merge", ""),
                         (self.assignment()["stage"], self.assignment()["waits_for"]))
        for kind in ("received", "question", "blocked", "done", "failed"):
            with self.subTest(kind):
                store.add_event("A1", "paused", "na CI")
                store.add_event("A1", kind, "x")
                self.assertEqual("", self.assignment()["waits_for"])

    def test_a_report_on_a_closed_assignment_is_only_an_event(self):
        store.add_event("A1", "progress", "testy")
        store.close_assignment("A1")
        closed = self.assignment()
        for kind in ("question", "progress", "paused", "done"):
            store.add_event("A1", kind, "po czasie")
        self.assertEqual(closed, self.assignment())
        self.assertEqual(5, len(store.unacked()))

    def test_condition_events_leave_the_assignment_alone(self):
        before = self.assignment()
        for kind in ("pane_blocked", "pane_closed", "quiet", "undelivered",
                     "pause_check", "changed"):
            store.add_event("A1", kind, "x")
        self.assertEqual(before, self.assignment())

    def crash_after_append(self, *args, **kwargs):
        with mock.patch.object(store, "_write", side_effect=OSError), self.assertRaises(OSError):
            store.add_event(*args, **kwargs)

    def test_retry_with_the_same_key_applies_a_report_lost_in_a_crash(self):
        self.crash_after_append("A1", "question", "który?", key="q")
        self.assertEqual(1, store.add_event("A1", "question", "który?", key="q"))
        self.assertEqual("waiting", self.assignment()["state"])
        self.assertEqual(1, self.assignment()["last_report"]["seq"])
        self.assertEqual([1], [q["seq"] for q in store.open_questions("A1")])
        self.assertEqual([1], self.seqs())

    def test_the_next_locked_call_applies_a_report_lost_in_a_crash(self):
        self.crash_after_append("A1", "question", "który?")
        store.answer_question("A1", 1)
        self.assertEqual("waiting", self.assignment()["state"])
        self.assertEqual([self.clock], [q["answered_at"] for q in self.assignment()["questions"]])

    def test_sequence_is_not_reused_after_a_lost_log_tail(self):
        log = self.home / "events.jsonl"
        for seen in (lambda: (store.mark_woken([1], 1.0), store.ack(1)),
                     lambda: store.mark_woken([2], 1.0),
                     lambda: None):
            store.add_event("A1", "done", "a")
            seen()
            log.write_bytes(b"")
        self.assertEqual(4, store.add_event("A1", "done", "b"))
        self.assertEqual([4], self.seqs())

    def logged(self, name="events.jsonl") -> list:
        path = self.home / name
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        return [json.loads(line)["seq"] for line in lines]

    def test_every_write_can_be_told_from_the_one_before_within_one_instant(self):
        times = []
        with mock.patch.object(time, "time_ns", lambda: 5):
            for _ in range(3):
                store.update(lambda reg: None)
                times.append((self.home / "register.json").stat().st_mtime_ns)
        self.assertEqual(sorted(set(times)), times)

    def test_events_handled_a_week_ago_move_to_the_archive(self):
        for kind, key in (("done", None), ("done", "still holds"), ("done", None),
                          ("failed", None)):
            store.add_event("A1", kind, "stare", key=key)
        store.mark_woken([1, 2, 3], 50.0)
        store.ack(3)
        self.clock += 7 * 86400
        store.add_event("A1", "progress", "nowe")
        store.ack(5)
        store.archive({"still holds"})
        self.assertEqual([1, 2, 3, 4, 5], self.logged())
        self.assertEqual(self.logged("events-archive.jsonl"), [])  # seven days, not over
        self.clock += 1
        store.archive({"still holds"})
        # 4 was never acknowledged, 5 is too young, 2 names a condition that still holds
        self.assertEqual(([2, 4, 5], [1, 3]),
                         (self.logged(), self.logged("events-archive.jsonl")))
        reg = store.load()
        self.assertEqual(([2, 5], ["2"]), (reg["acked"], list(reg["woken"])))
        self.assertEqual([4], self.seqs())
        self.assertEqual(6, store.add_event("A1", "progress", "dalej"))

    def test_no_number_is_used_again_once_the_log_is_empty(self):
        store.add_event("A1", "progress", "x")
        store.ack(1)
        self.clock += 8 * 86400
        store.archive(set())
        self.assertEqual(([], [1]), (self.logged(), self.logged("events-archive.jsonl")))
        self.assertEqual(2, store.add_event("A1", "progress", "y"))

    def test_the_last_events_are_found_past_older_ones_kept_in_the_log(self):
        for text, key in (("a", "holds"), ("b", None), ("c", None)):
            store.add_event("A1", "progress", text, key=key)
        store.ack(2)
        self.clock += 8 * 86400
        store.archive({"holds"})
        self.assertEqual([(2, False), (3, True)],
                         [(e["seq"], e["unacked"]) for e in store.events_of("A1", 2)])
        self.assertEqual([1, 2, 3], [e["seq"] for e in store.events_of("A1", 3)])

    def test_nothing_another_process_appends_is_lost_to_the_archiving(self):
        self.clock = time.time() + 8 * 86400  # everything the writers append is a week old
        procs = [subprocess.Popen([sys.executable, "-c", ADD_25, SCRIPTS, str(p)])
                 for p in range(4)]
        while any(p.poll() is None for p in procs):
            store.ack(10 ** 6)
            store.archive(set())
        self.assertEqual([0] * 4, [p.returncode for p in procs])
        self.assertEqual(sorted(self.logged("events-archive.jsonl") + self.logged()),
                         list(range(1, 101)))
        self.assertTrue(self.logged("events-archive.jsonl"))

    def test_truncated_last_line_is_skipped(self):
        store.add_event("A1", "progress", "a")
        with open(self.home / "events.jsonl", "ab") as log:
            log.write('{"seq": 2, "text": "ż'.encode("utf-8")[:-1])
        self.assertEqual([1], self.seqs())
        self.assertEqual(2, store.add_event("A1", "progress", "b"))
        self.assertEqual([1, 2], self.seqs())


if __name__ == "__main__":
    unittest.main()
