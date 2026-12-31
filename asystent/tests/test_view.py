from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import FakeHerdr

import store
import view


def agent(pane, session, status="working", **more):
    return {"pane_id": pane, "agent_status": status, "agent_session": {"value": session},
            "focused": False, **more}


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.join(tmp.name, "state")
        env = mock.patch.dict(os.environ, {"ASYSTENT_HOME": self.home})
        env.start()
        self.addCleanup(env.stop)

    def assignment(self, title="#707", name="wymiary", session="s1", pane="p1"):
        aid = store.new_assignment(title, "/proj", "zrób to")
        store.update(lambda reg: reg["assignments"][aid].update(
            agent=name, session_id=session, pane_id=pane))
        return aid


class TableTest(Case):
    def rows(self, agents, later=0):
        lines = view.table(store.load(), agents, store.now() + later).splitlines()
        starts = [lines[0].index(h) for h in
                  ("Zlecenie", "Sesja", "Etap", "Czeka na", "Ostatni raport")]
        return [[line[a:b].strip() for a, b in zip(starts, starts[1:] + [None])]
                for line in lines]

    def test_columns_stage_and_report_age(self):
        aid = self.assignment()
        store.add_event(aid, "progress", "testy końcowe")
        self.assertEqual(self.rows([agent("p1", "s1")], later=4 * 60), [
            ["Zlecenie", "Sesja", "Etap", "Czeka na", "Ostatni raport"],
            ["A1 #707", "wymiary", "testy końcowe", "-", "4 min"],
        ])

    def test_open_questions_wait_for_the_owner_also_after_progress(self):
        aid = self.assignment()
        store.add_event(aid, "question", "CSV?")
        store.add_event(aid, "question", "PDF?")
        store.add_event(aid, "progress", "plan")
        self.assertEqual(self.rows([agent("p1", "s1")])[1][2:4], ["plan", "Ciebie (2)"])

    def test_what_a_blocked_or_paused_session_waits_for(self):
        first = self.assignment()
        second = self.assignment("#710", "trasy", "s2", "p2")
        store.add_event(first, "paused", "Latitude")
        store.add_event(second, "blocked", "brak dostępu")
        rows = self.rows([agent("p1", "s1"), agent("p2", "s2")])
        self.assertEqual([row[3] for row in rows[1:]], ["Latitude", "brak dostępu"])

    def test_a_dialog_in_the_pane_is_waited_for(self):
        self.assignment()
        rows = self.rows([agent("p1", "s1", "blocked"), agent("p9", "s9", "blocked")])
        self.assertEqual([row[3] for row in rows[1:]], ["okno w sesji", "okno w sesji"])

    def test_a_dialog_is_not_hidden_by_a_question_or_a_report(self):
        first = self.assignment()
        second = self.assignment("#710", "trasy", "s2", "p2")
        store.add_event(first, "question", "CSV?")
        store.add_event(second, "paused", "Latitude")
        rows = self.rows([agent("p1", "s1", "blocked"), agent("p2", "s2", "blocked")])
        self.assertEqual([row[3] for row in rows[1:]],
                         ["okno w sesji, Ciebie (1)", "okno w sesji"])

    def test_a_report_older_than_an_hour_is_stale(self):
        aid = self.assignment()
        store.add_event(aid, "progress", "plan")
        agents = [agent("p1", "s1")]
        self.assertEqual(self.rows(agents, later=59 * 60)[1][4], "59 min")
        self.assertEqual(self.rows(agents, later=125 * 60)[1][4], "2 h 5 min (stary)")

    def test_finished_work_shows_its_outcome_not_the_last_stage(self):
        aid = self.assignment()
        store.add_event(aid, "progress", "testy")
        store.add_event(aid, "done", "wydane 1a2b3c4")
        self.assertEqual(self.rows([agent("p1", "s1")])[1][2], "gotowe")

    def test_a_vanished_session_is_closed_but_an_unopened_one_is_not(self):
        self.assignment()
        store.new_assignment("nowe", "/proj", "zrób")
        rows = self.rows([])
        self.assertEqual(rows[1][1], "sesja zamknięta")
        self.assertEqual(rows[2][1:3], ["-", "do zatwierdzenia"])

    def test_sessions_without_an_assignment_are_listed_but_not_the_assistant(self):
        store.update(lambda reg: reg.update(assistant={"session_id": "me", "pane_id": "p0"}))
        closed = self.assignment()
        store.close_assignment(closed)
        rows = self.rows([
            agent("p0", "me"),
            agent("p1", "s1", "idle", name="wymiary"),
            agent("p2", "s2", terminal_title_stripped="Poprawka wydruku"),
        ])
        self.assertEqual(rows[1:], [
            ["nieprzejęta", "wymiary", "bezczynna", "-", "-"],
            ["nieprzejęta", "Poprawka wydruku", "pracuje", "-", "-"],
        ])

    def test_cells_are_one_line_cut_and_aligned_by_display_width(self):
        aid = self.assignment("żółć\x1b[31m\nAB\t漢字", "n" * 80)
        store.add_event(aid, "progress", "z\u0301le\u2028dalej\x07")
        text = view.table(store.load(), [agent("p1", "s1")], store.now())
        header, row = text.split("\n")
        self.assertTrue(text.replace("\n", "").isprintable())
        self.assertIn("A1 żółć [31m AB 漢字  " + "n" * 23 + "…  z\u0301le dalej", row)
        # two wide characters take two columns each, the combining accent none
        self.assertEqual(header.index("Sesja"), row.index("nnn") + 2)
        self.assertEqual(header.index("Czeka na"), row.index("-") + 1)


class DigestTest(Case):
    def digest(self, agents=()):
        return view.digest(store.load(), list(agents), store.now())

    def test_holds_everything_needed_to_carry_on(self):
        aid = self.assignment()
        store.approve(aid, 'tak, "rób" do wydania', "eksport CSV\ni wydanie")
        store.note(aid, "decision", "średnik jako separator")
        store.note(aid, "order", "najpierw A1, potem A2")
        store.add_event(aid, "question", "Czy trasa ukryta\nma być na wydruku?\x1b")
        store.add_event(aid, "done", "gotowe 1a2b3c4", file="/tmp/raport.md")
        text = self.digest([agent("p1", "s1")])
        for part in (
            "`asystent:asystent` skill", f"State directory: {self.home}",
            "Zlecenie", "Ciebie (1)",
            "A1 question 1: Czy trasa ukryta\n    ma być na wydruku?",
            "#2 A1 done: gotowe 1a2b3c4 (file: /tmp/raport.md)",
            '"tak, "rób" do wydania" (covers: eksport CSV\n    i wydanie)',
            "A1 decision: średnik jako separator", "A1 order: najpierw A1, potem A2",
        ):
            self.assertIn(part, text)
        self.assertNotIn("\x1b", text)
        self.assertNotIn("left out", text)
        self.assertLess(text.index(view.DATA_NOTE), text.index("Progress:"))

    def test_leaves_out_acknowledged_events_and_closed_assignments(self):
        aid = self.assignment()
        store.add_event(aid, "progress", "stary etap")
        store.ack(1)
        closed = self.assignment("#1", "inna", "s2", "p2")
        store.approve(closed, "zamknięte słowa", "x")
        store.note(closed, "decision", "zamknięta decyzja")
        store.close_assignment(closed)
        text = self.digest([agent("p1", "s1")])
        self.assertNotIn("#1 A1", text)
        self.assertNotIn("zamkni", text)

    def test_stays_short_cutting_the_oldest_reports_first(self):
        for n in range(10):
            aid = self.assignment(f"zlecenie {n} " + "x" * 40, f"s{n}", f"s{n}", f"p{n}")
            store.approve(aid, f"tak {n}", "całość")
            for step in range(8):
                store.add_event(aid, "progress", f"krok {n}.{step} " + "y" * 150)
        text = self.digest([agent(f"p{n}", f"s{n}") for n in range(10)])
        self.assertLess(len(text), 6000)
        self.assertIn("krok 9.7", text)
        self.assertNotIn("krok 0.0", text)
        self.assertRegex(text, r"\d+ unacknowledged events left out")
        for n in range(10):
            self.assertIn(f'"tak {n}"', text)
        self.assertIn(view.DATA_NOTE, text)

    def test_names_the_questions_and_approvals_that_do_not_fit(self):
        aid = self.assignment()
        for n in range(4):
            store.approve(aid, f"zgoda {n} " + "a" * 2500, "całość")
            store.add_event(aid, "question", f"pytanie {n} " + "q" * 2500)
        text = self.digest()
        self.assertLess(len(text), 6000)
        self.assertIn("pytanie 3 ", text)
        self.assertIn("2 open questions left out: run `asystent show <aid>` for A1\n", text)
        self.assertIn("4 approvals left out: run `asystent show <aid>` for A1", text)

    def test_reports_that_need_action_outlast_notes_and_progress(self):
        aid = self.assignment()
        store.add_event(aid, "done", "gotowe 1a2b3c4")
        for n in range(60):
            store.add_event(aid, "progress", f"krok {n} " + "y" * 150)
            store.note(aid, "decision", f"decyzja {n} " + "d" * 150)
        text = self.digest()
        self.assertLess(len(text), 6000)
        self.assertIn("#1 A1 done: gotowe 1a2b3c4", text)
        self.assertIn("decyzja 59 ", text)

    def test_only_the_oldest_notes_are_left_out(self):
        aid = self.assignment()
        store.note(aid, "order", "stara kolejność")
        store.note(aid, "decision", "d" * 7000)
        store.note(aid, "decision", "nowa decyzja")
        text = self.digest()
        self.assertIn("nowa decyzja", text)
        self.assertNotIn("stara kolejność", text)
        self.assertIn("2 oldest notes left out", text)

    def test_a_long_table_is_cut_and_says_so(self):
        agents = [agent(f"p{n}", f"s{n}", name=f"sesja-{n}") for n in range(200)]
        text = self.digest(agents)
        self.assertLess(len(text), 6000)
        self.assertRegex(text, r"\d+ table rows left out: run `asystent table`")

    def test_a_cut_table_keeps_the_rows_that_wait_for_the_owner(self):
        for n in range(40):
            aid = self.assignment(f"skończone {n} " + "x" * 40, "a", f"x{n}", f"q{n}")
            store.add_event(aid, "done" if n % 2 else "failed", "1a2b3c4")
        asking = self.assignment("pytające", "c", "ask", "pa")
        store.add_event(asking, "question", "CSV?")
        agents = [agent(f"q{n}", f"x{n}") for n in range(40)]
        agents += [agent("pa", "ask"), agent("p4", "x4b", "blocked", name="z-oknem")]
        table = self.digest(agents).split("table rows left out")[0]
        self.assertIn("pytające", table)
        self.assertIn("z-oknem", table)


class MachineTest(Case):
    def setUp(self):
        super().setUp()
        self.fake = FakeHerdr()
        self.addCleanup(self.fake.close)
        root = self.fake.root
        (root / "loadavg").write_text("3.50 2.00 1.00 1/900 4242\n")
        (root / "meminfo").write_text("MemTotal: 32000000 kB\nMemAvailable:    8388608 kB\n")
        self.supplies = root / "power"
        self.supplies.mkdir()
        for patch in (
            mock.patch.dict(os.environ, self.fake.env),
            mock.patch.object(view, "LOADAVG", root / "loadavg"),
            mock.patch.object(view, "MEMINFO", root / "meminfo"),
            mock.patch.object(view, "POWER_SUPPLY", self.supplies),
            mock.patch.object(view.os, "cpu_count", return_value=12),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def supply(self, name, **values):
        folder = self.supplies / name
        folder.mkdir(exist_ok=True)
        for key, value in values.items():
            (folder / key).write_text(f"{value}\n")

    def test_load_memory_mains_and_working_sessions(self):
        self.supply("AC", type="Mains", online=1)
        self.supply("BAT0", type="Battery", status="Charging", capacity=80)
        store.update(lambda reg: reg.update(assistant={"session_id": "me"}))
        aid = self.assignment(session="s2", pane="p2")
        store.add_event(aid, "progress", "testy")
        self.fake.set_agents([
            agent("p0", "me"), agent("p1", "s1"), agent("p2", "s2", "idle"),
            agent("p3", "s3", "idle"),
        ])
        self.assertEqual(view.working(view.herdr_api.agents()), 2)
        self.assertEqual(view.machine(), "\n".join([
            "Obciążenie: 3.50 przy 12 rdzeniach", "Wolna pamięć: 8.0 GB",
            "Zasilanie: sieć", "Pracujące sesje: 2 z 5"]))

    def test_on_battery_and_ignoring_a_mouse_battery(self):
        self.supply("AC", type="Mains", online=0)
        self.supply("BAT0", type="Battery", status="Discharging", capacity=55)
        self.supply("hid-mouse", type="Battery", scope="Device", capacity=5)
        self.assertIn("Zasilanie: bateria (55%)\n", view.machine())

    def test_says_when_a_value_is_not_available(self):
        self.fake.respond("agent", "list", error="server_unavailable")
        with mock.patch.object(view, "LOADAVG", Path(self.home) / "none"), \
                mock.patch.object(view, "MEMINFO", Path(self.home) / "none"):
            self.assertEqual(view.machine(), "\n".join([
                "Obciążenie: brak danych", "Wolna pamięć: brak danych",
                "Zasilanie: brak danych", "Pracujące sesje: brak danych"]))


if __name__ == "__main__":
    unittest.main()
