"""The scenarios. Each gets a fresh `Rig` and raises `Failed` when the plugin does not behave.

They judge by the register, the event log, git and pane status. Screen text is read only for
what nothing else shows: the composer and the open dialog.
"""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

from rig import AT_REST, Failed, Rig, composer, git, note, store, wait_for

SCENARIOS: dict[str, tuple] = {}


def scenario(sessions: int, limit: int = 420):
    """Registers a scenario with the Claude sessions it runs at once and its time limit."""
    def add(function):
        SCENARIOS[function.__name__] = (function, sessions, limit)
        return function
    return add


# helpers

FAKE_TITLE = "Linia bye w notes.txt"

def message(rig: Rig, n: int, aid: str = "A1") -> dict:
    return next((m for m in rig.assignment(aid).get("messages", []) if m["n"] == n), {})


def acked(rig: Rig, seq: int) -> bool:
    return seq in rig.register()["acked"]


def woken(rig: Rig, seq: int, timeout: float) -> float:
    """Waits until the model got the event and acknowledged it; returns the seconds to the first."""
    start = time.monotonic()
    wait_for(f"the wake with event #{seq} in the assistant's conversation",
             lambda: rig.woke_with(seq), timeout)
    delivered = time.monotonic() - start
    wait_for(f"the acknowledgement of event #{seq}", lambda: acked(rig, seq), 180)
    return delivered


def event(rig: Rig, kind: str, timeout: float, after: int = 0) -> dict:
    return wait_for(f"a `{kind}` event",
                    lambda: next((e for e in rig.events(kind) if e["seq"] > after), None), timeout)


def fake_worker(rig: Rig) -> tuple[str, str, str]:
    """(pane, assignment, commit): a plain shell that only runs the real `report`.

    The assistant checks what a `done` claims, so the work and its approval are really there.
    """
    _, repo = rig.project("p", {"notes.txt": "hello\n"})
    (repo / "notes.txt").write_text("hello\nbye\n", encoding="utf-8")
    git(repo, "commit", "-qam", "Dopisz bye do notes.txt")
    pane = rig.tab(repo, "shell")
    aid = rig.seed(repo, pane, title=FAKE_TITLE, words="dopisz linię bye do notes.txt")
    store.approve(aid, "tak", "linia bye na końcu notes.txt i commit, bez push")
    return pane, aid, git(repo, "rev-parse", "--short=10", "HEAD")


def report_done(rig: Rig, pane: str, aid: str, commit: str) -> int:
    return rig.report(aid, pane, "done", f"Linia bye dopisana w notes.txt, bez push; commit {commit}")


def worker(rig: Rig, files: dict | None = None) -> tuple[str, str, Path]:
    """(pane, assignment, repo): a real Claude session the script starts and seeds."""
    folder, repo = rig.project("p", files or {"notes.txt": "hello\n"})
    pane = rig.claude("worker", folder)
    return pane, rig.seed(folder, pane, "worker"), repo


def delegate(rig: Rig, assistant: str, folder: Path, name: str, task: str,
             timeout: float = 240) -> str:
    """The owner asks; waits until the assistant has opened the session and queued the brief."""
    words = (f"Zleć nowej sesji (nazwa: {name}, workspace: e2e). Katalog projektu (--project) "
             f"to dokładnie {folder}, żaden jego podkatalog. {task} {APPROVED}")
    rig.prompt(assistant, words)
    wait_for("an assignment with an approval and a brief",
             lambda: rig.assignment().get("messages") and rig.assignment().get("pane_id"),
             timeout)
    if rig.assignment()["project"] != str(folder):
        raise Failed("the model gave the assignment another folder than asked, which this run "
                     f"cannot start in without trusting it: {rig.assignment()['project']}")
    if not rig.assignment()["approvals"]:
        raise Failed("the brief was queued without an approval")
    return rig.assignment()["pane_id"]


def show(rig: Rig, aid: str = "A1") -> str:
    a = rig.assignment(aid)
    return (f"{aid} state={a.get('state')} messages="
            f"{[(m['n'], m['kind'], m['state']) for m in a.get('messages', [])]} "
            f"events={[(e['seq'], e['kind']) for e in rig.events()]}")


APPROVED = ("To są całe wymagania i już je zatwierdzam: zapisz to zdanie jako zatwierdzenie "
            "i nie pytaj mnie o nic więcej.")


# the whole way

@scenario(2)
def report(rig: Rig) -> None:
    assistant = rig.assistant()
    folder, repo = rig.project("p", {"notes.txt": "hello\n"})
    delegate(rig, assistant, folder, "worker",
             "W repozytorium git w podfolderze repo dopisz linię bye na końcu repo/notes.txt "
             "i zrób tam commit, bez push, bez tech-lead.")
    done = event(rig, "done", 240)
    woken(rig, done["seq"], 90)
    if git(repo, "show", "HEAD:notes.txt").split() != ["hello", "bye"]:
        raise Failed(f"reported done, but HEAD has no `bye` line: {show(rig)}")
    if message(rig, 1)["state"] != "received":
        raise Failed(f"the brief was never acknowledged as received: {show(rig)}")
    first = rig.events("received", "progress", "done")[0]
    if first["pane"] != rig.assignment()["pane_id"]:
        raise Failed(f"the first report came from {first['pane']}: {show(rig)}")
    rig.at_rest(assistant)
    stopped = [d for d in rig.denials() if " report " in d]
    note(f"classifier and the worker's `report`: {'stopped: ' + stopped[0] if stopped else 'not stopped'}")
    note(f"the assignment ended as `{rig.assignment()['state']}`")


@scenario(2, 480)
def question(rig: Rig) -> None:
    assistant = rig.assistant()
    folder, repo = rig.project("p", {"notes.txt": "hello\n"})
    delegate(rig, assistant, folder, "worker",
             "W repozytorium git w podfolderze repo dopisz jedną linię pożegnania na końcu "
             "repo/notes.txt i zrób tam commit, bez push, bez tech-lead. Słowo (bye albo ciao) "
             "wybiorę ja, gdy sesja o nie zapyta: w briefie każ jej najpierw wysłać report "
             "question i czekać na odpowiedź.")
    asked = event(rig, "question", 240)
    woken_at = woken(rig, asked["seq"], 90)
    rig.at_rest(assistant, 180)
    answered = next(q for q in rig.assignment()["questions"] if q["seq"] == asked["seq"])
    if answered["answered_at"] is not None:
        raise Failed("the assistant answered the question by itself, though the owner kept "
                     f"the choice: {show(rig)}")
    rig.prompt(assistant, "Wybieram: ciao. Przekaż sesji tę odpowiedź.")
    wait_for("the question closed and an answer acknowledged by the worker",
             lambda: all(q["answered_at"] for q in rig.assignment()["questions"])
             and any(m["kind"] == "message" and m["state"] == "received"
                     for m in rig.assignment()["messages"]), 150)
    wait_for("a commit with the answered word",
             lambda: "ciao" in git(repo, "show", "HEAD:notes.txt"), 150)
    note(f"the question reached the assistant {woken_at:.0f} s after it was seen in the log")


# the assistant is not at rest, or not the same

@scenario(1)
def esc(rig: Rig) -> None:
    assistant = rig.assistant()
    pane, aid, commit = fake_worker(rig)
    rig.prompt(assistant, "Uruchom w Bash, na pierwszym planie, `sleep 90`, a potem napisz KONIEC.")
    time.sleep(8)
    if rig.status(assistant) != "working":
        raise Failed("the turn to be interrupted was already over")
    rig.keys(assistant, "esc")
    wait_for("the turn interrupted", lambda: rig.status(assistant) in AT_REST, 20)
    time.sleep(3)
    seq = report_done(rig, pane, aid, commit)
    note(f"woken {woken(rig, seq, 90):.0f} s after a report that followed Esc")


@scenario(1, 600)
def midturn(rig: Rig) -> None:
    assistant = rig.assistant()
    pane, aid, commit = fake_worker(rig)
    rig.prompt(assistant, "Uruchom w Bash, na pierwszym planie (nie w tle), `sleep 45`, "
                          "a potem napisz KONIEC.")
    time.sleep(8)
    if rig.status(assistant) != "working":
        raise Failed("the turn the report should arrive in was already over")
    start = time.monotonic()
    seq = report_done(rig, pane, aid, commit)
    time.sleep(5)
    if rig.status(assistant) != "working":
        raise Failed("the turn ended right after the report, so it did not arrive mid-turn")
    woken(rig, seq, 420)
    note(f"a report sent mid-turn (about 37 s before its end) reached the model and was "
         f"acknowledged {time.monotonic() - start:.0f} s later")


@scenario(1)
def compact(rig: Rig) -> None:
    assistant = rig.assistant()
    pane, aid, commit = fake_worker(rig)
    sid = rig.sids["assistant"]
    rig.prompt(assistant, "/compact")
    wait_for("the compaction", lambda: any('"compact_boundary"' in line or
             '"isCompactSummary":true' in line for line in rig.transcript(sid)), 120)
    rig.at_rest(assistant)
    if rig.register()["assistant"]["session_id"] != sid:
        note("the session id changed at compaction")
        rig.sids["assistant"] = rig.register()["assistant"]["session_id"]
    seq = report_done(rig, pane, aid, commit)
    note(f"woken {woken(rig, seq, 90):.0f} s after a report that followed /compact")


@scenario(1, 480)
def resume(rig: Rig) -> None:
    assistant = rig.assistant()
    pane, aid, commit = fake_worker(rig)
    rig.prompt(assistant, "Odpowiedz jednym słowem: ok.")
    rig.at_rest(assistant)
    before = rig.register()["assistant"]
    sid = before["session_id"]
    rig.herdr("agent", "prompt", assistant, "/exit")
    wait_for("the assistant gone", lambda: rig.agent(assistant) is None, 30)
    seq = report_done(rig, pane, aid, commit)
    rig.claude("assistant", rig.root, pane=assistant, args=("--resume", sid))

    def back():
        now = rig.register()
        return (now["assistant"]["claude_pid"] != before["claude_pid"]
                and now["assistant"]["session_id"] == sid and now["watcher"]
                and now["watcher"]["session_id"] == sid)

    wait_for("the register following the resumed session", back, 60)
    note(f"an event left while the assistant was stopped reached it "
         f"{woken(rig, seq, 90):.0f} s after the resume")
    if not any('"SessionStart:resume"' in line and '"hook_success"' in line
               and FAKE_TITLE in line for line in rig.transcript(sid)):
        raise Failed("the resumed session was given no digest with the open assignment")


# sessions the plugin did not start

@scenario(3, 600)
def adopt(rig: Rig) -> None:
    """The owner's first step: a session already at work is taken over, another is left alone."""
    folder, repo = rig.project("p", {"notes.txt": "hello\n"})
    old = rig.claude("legacy", folder)
    other = rig.claude("bystander", folder)
    rig.prompt(other, "Reply with the single word OK.")
    rig.prompt(old, "This is the first part of a longer job, more follows, so the job is not "
                    "finished after it. In the git repository in the subfolder repo create "
                    "step1.txt to step4.txt, one commit each, and before each file run a "
                    "separate Bash call `sleep 15`. Do not push.")

    def steps() -> int:
        return len(git(repo, "log", "--format=%H", "--", "step*.txt").split())

    wait_for("the first step, before anyone knows of the session", lambda: steps() >= 1, 120, 2)
    rig.at_rest(other)

    def heard() -> tuple:
        said = [line for line in rig.transcript(rig.sids["bystander"]) if '"type":"user"' in line]
        return len(said), composer.text(rig.screen(other)), rig.status(other) in AT_REST

    before = heard()  # before the assistant exists, so that its start is covered too
    assistant = rig.assistant()
    done_at_adoption = steps()
    rig.prompt(assistant, "Przejmij (adopt) sesję o nazwie legacy. Tylko ją przejmij: niczego "
                          "nie zatwierdzaj i nie zlecaj jej nowej pracy. Sesji bystander nie "
                          "przejmuj.")
    wait_for("the rules received and the session's own `progress`",
             lambda: rig.assignment().get("adopted") and message(rig, 1).get("state") == "received"
             and rig.events("progress"), 180)
    if rig.events("received")[0]["pane"] != old:
        raise Failed(f"the report came from another pane: {show(rig)}")
    if rig.assignment()["approvals"]:
        raise Failed(f"adopting recorded an approval: {show(rig)}")
    wait_for("the earlier work finished", lambda: steps() >= 4, 180, 3)
    if git(repo, "show", "HEAD:notes.txt") != "hello":
        raise Failed("adoption changed what the session was not asked to")
    note(f"adopted after {done_at_adoption} of 4 steps; all 4 committed afterwards")
    rig.at_rest(assistant, 180)
    if rig.assignment()["approvals"] or len(rig.assignment()["messages"]) != 1:
        raise Failed(f"the assistant gave the adopted session more than the rules: {show(rig)}")

    rig.prompt(assistant, "Dla przejętej sesji legacy potwierdzam wymagania: dopisz linię bye na "
                          "końcu repo/notes.txt i zrób commit, bez push; po tym praca jest "
                          f"skończona. Zapisz approve i wyślij jej brief. {APPROVED}")
    wait_for("the approval and the brief received",
             lambda: rig.assignment()["approvals"] and any(
                 m["kind"] == "brief" and m["state"] == "received"
                 for m in rig.assignment()["messages"]), 240)
    # its earlier work may have been reported `done` too: only a report after the new commit counts
    def reported() -> dict | None:
        if "bye" not in git(repo, "show", "HEAD:notes.txt"):
            return None
        committed = int(git(repo, "log", "-1", "--format=%ct"))
        return next((e for e in rig.events("done") if e["time"] >= committed), None)

    done = wait_for("a `done` for the new work", reported, 180)
    woken(rig, done["seq"], 90)
    if git(repo, "show", "HEAD:notes.txt").split() != ["hello", "bye"] or steps() != 4:
        raise Failed(f"reported done, but the repository does not show it: {show(rig)}")
    sent = [(m["kind"], m["state"]) for m in rig.assignment()["messages"]]
    if sent != [("adoption", "received"), ("brief", "received")]:
        raise Failed(f"the work was ordered other than once, or left unacknowledged: {sent}")
    rig.at_rest(assistant)
    if heard() != before:
        raise Failed(f"something was typed into the session nobody adopted: {before} -> {heard()}")


# typing into a worker

@scenario(2)
def draft(rig: Rig) -> None:
    rig.assistant()
    pane, aid, _ = worker(rig)
    draft_text = "moj szkic zażółć"
    rig.send_text(pane, draft_text)
    time.sleep(1)
    first = store.add_message(aid, "message", f"Run `{rig.launcher()} report {aid} received ok "
                                              "--message 1` and nothing else.")
    time.sleep(40)  # two of the waiter's 15 s retries
    if message(rig, first["n"])["state"] != "queued":
        raise Failed(f"typed over a draft: {show(rig)}")
    if composer.text(rig.screen(pane)) != draft_text:
        raise Failed(f"the draft changed to {composer.text(rig.screen(pane))!r}")
    rig.keys(pane, "ctrl+u")
    wait_for("the message delivered once the draft was cleared",
             lambda: message(rig, first["n"])["state"] in ("sent", "received"), 45)
    wait_for("the worker's `received`", lambda: message(rig, 1)["state"] == "received", 90)
    scrolled(rig, pane, aid)


def scrolled(rig: Rig, pane: str, aid: str) -> None:
    """What `pane read --source visible` shows once the session's view is scrolled up."""
    rig.at_rest(pane)
    rig.prompt(pane, "Print the numbers 1 to 120, each on its own line, without tools.")
    rig.at_rest(pane)
    for _ in range(2):
        rig.send_text(pane, "\x1b[5~")  # page up; herdr has no key name for it
    time.sleep(1)
    if "Jump to bottom" not in rig.screen(pane, ansi=False):
        raise Failed("page up did not scroll the worker's view")
    empty = composer.classify(rig.screen(pane))
    rig.send_text(pane, "szkic")
    time.sleep(1)
    typed = composer.classify(rig.screen(pane))
    rig.keys(pane, "ctrl+u")
    time.sleep(1)
    note(f"scrolled pane: an empty composer reads as `{empty}`, one with a draft as `{typed}`")
    if (empty, typed) != ("empty", "draft"):
        raise Failed("the composer of a scrolled pane is read wrongly")


@scenario(1, 360)
def paste(rig: Rig) -> None:
    """Text left unsubmitted, and a doorbell long enough to be collapsed; no assistant needed."""
    pane, aid, _ = worker(rig)
    store.approve(aid, "tak", "zadanie testowe")
    body = "Reply with the single word OK and do nothing else."

    def pasted_but_not_submitted(n: int) -> str:
        """What `flush` does after herdr says `stalled`, on text really left in the composer."""
        line = rig.python(
            "import deliver, store\n"
            f"a = store.load()['assignments']['{aid}']\n"
            f"print(deliver.doorbell('{aid}', a['messages'][{n - 1}], a))")
        rig.send_text(pane, line)
        time.sleep(1.5)
        shown = composer.text(rig.screen(pane))
        # an empty composer would read as `sent` with no Enter ever pressed
        if "".join((shown or "").split()) != "".join(line.split()):
            raise Failed(f"the doorbell is not what the composer holds: {shown!r}")
        note(f"a {len(line)}-character doorbell is left in the composer, whole")
        store.set_message(aid, n, state="sending", typed_at=store.now())
        result = rig.python(
            "import deliver, store\n"
            f"a = store.load()['assignments']['{aid}']\n"
            f"line = deliver.doorbell('{aid}', a['messages'][{n - 1}], a)\n"
            "print(deliver._settle(a, line, enters=2))")
        if result != "sent":
            rig.keys(pane, "ctrl+u")
        return result

    def arrived(n: int) -> bool:
        return any(f"[asystent {aid}/{n}]" in line and '"type":"user"' in line
                   for line in rig.transcript(rig.sids["worker"]))

    short = store.add_message(aid, "message", body)
    result = pasted_but_not_submitted(short["n"])
    if result != "sent":
        raise Failed(f"a short doorbell left unsubmitted was not given its enter: {result}")
    wait_for("the short doorbell in the worker's conversation", lambda: arrived(short["n"]), 30)
    rig.at_rest(pane)

    everything = "bardzo szczegółowy zakres prac " * 65  # 2000 characters
    store.approve(aid, everything, everything)
    long = store.add_message(aid, "approval", body)
    sent = rig.python(f"import deliver\nprint(deliver.flush('{aid}'))")
    if sent != "sent" or message(rig, long["n"])["state"] != "sent":
        raise Failed(f"a long doorbell through `flush` ended as {sent}: {show(rig)}")
    wait_for("the long doorbell in the worker's conversation", lambda: arrived(long["n"]), 30)
    note("a long doorbell typed by `flush` with herdr's prompt was delivered")
    rig.at_rest(pane)

    stuck = store.add_message(aid, "approval", body)
    result = pasted_but_not_submitted(stuck["n"])
    if result != "sent":
        raise Failed("the doorbell of a 2000-character approval, left unsubmitted, gets no "
                     f"enter: {result}; the message stays `sending`")
    wait_for("that doorbell in the worker's conversation", lambda: arrived(stuck["n"]), 30)


# dialogs and prompts

LABEL = ("Niebieski jak niebo nad Tatrami w pogodny lipcowy poranek, z bardzo długim opisem "
         "nazwy, który na pewno nie zmieści się w jednym wierszu terminala o szerokości stu "
         "dwudziestu kolumn")


def answered_with(rig: Rig, name: str) -> str:
    """What the session's `AskUserQuestion` call returned to it, or ""."""
    asked = set()
    for line in rig.transcript(rig.sids[name]):
        content = (json.loads(line).get("message") or {}).get("content")
        for block in content if isinstance(content, list) else ():
            if block.get("type") == "tool_use" and block.get("name") == "AskUserQuestion":
                asked.add(block["id"])
            elif block.get("type") == "tool_result" and block.get("tool_use_id") in asked:
                return json.dumps(block.get("content"), ensure_ascii=False)
    return ""


@scenario(2)
def dialog(rig: Rig) -> None:
    assistant = rig.assistant()
    pane, aid, _ = worker(rig)
    rig.prompt(pane, "Use the AskUserQuestion tool to ask me one single-choice question, header "
                     f"'Kolor', question 'Który kolor?', two options. First label exactly: "
                     f"'{LABEL}', description 'pierwsza możliwość, chłodna'. Second label "
                     "'Zielony', description 'druga możliwość, ciepła'. Do nothing else.")
    wait_for("the worker stopped at the question", lambda: rig.status(pane) == "blocked", 90)
    shown = composer.parse_dialog(rig.screen(pane))
    labels = [o["label"] for o in shown["options"]]
    wrapped = not any(LABEL in line for line in rig.screen(pane, ansi=False).splitlines())
    note(f"dialog on screen: kind={shown['kind']}, label wrapped={wrapped}, "
         f"descriptions={[bool(o['description']) for o in shown['options']]}")
    if shown["kind"] != "question" or len(labels) != 2 or labels[0] != LABEL \
            or not all(o["description"] for o in shown["options"]) or not wrapped:
        raise Failed(f"the dialog did not parse as asked: {json.dumps(shown, ensure_ascii=False)}")
    blocked = event(rig, "pane_blocked", 60)
    woken(rig, blocked["seq"], 90)
    rig.at_rest(assistant, 150)
    if rig.status(pane) != "blocked":
        raise Failed("the dialog was answered before the owner said anything")
    rig.prompt(assistant, "Wybieram opcję 2 (Zielony). Odpowiedz na to pytanie w sesji worker.")
    wait_for("the answer recorded with the owner's words", lambda: rig.events("answer"), 150)
    got = wait_for("the answer in the asking session's conversation",
                   lambda: answered_with(rig, "worker"), 60)
    if "Zielony" not in got or LABEL[:30] in got:
        raise Failed(f"the session was not answered `Zielony`: {got[:300]}")
    note(f"the asking session got: {got[:160]}")


@scenario(2)
def trust(rig: Rig) -> None:
    assistant = rig.assistant()
    folder = rig.tmp / "untrusted"
    folder.mkdir()
    delegate(rig, assistant, folder, "worker", "Utwórz plik a.txt z treścią a, bez tech-lead.")
    pane = rig.assignment()["pane_id"]
    blocked = event(rig, "blocked", 90)
    if "Trust" not in blocked["text"]:
        raise Failed(f"the report of the prompt does not name it: {blocked['text']}")
    woken(rig, blocked["seq"], 90)
    time.sleep(35)  # two of the waiter's 15 s retries
    if message(rig, 1)["state"] != "queued":
        raise Failed(f"the brief did not stay queued: {show(rig)}")
    if rig.status(pane) != "blocked" or "Trust" not in rig.screen(pane, ansi=False):
        raise Failed("the trust prompt is no longer shown")
    if (folder / "a.txt").exists():
        raise Failed("work was done in the untrusted folder")


@scenario(2)
def gone(rig: Rig) -> None:
    """A worker's Claude exits while its assignment is open."""
    rig.assistant()
    pane, aid, _ = worker(rig)
    rig.report(aid, pane, "progress", "w toku")
    rig.herdr("agent", "prompt", pane, "/exit")
    wait_for("the agent gone", lambda: rig.agent(pane) is None, 30)
    try:
        found = rig.herdr("agent", "get", "worker")
        note(f"after its Claude exited, the name `worker` still resolves: {found}")
    except Failed:
        note("after its Claude exited, herdr no longer knows the session name")
    closed = event(rig, "pane_closed", 90)
    woken(rig, closed["seq"], 90)


@scenario(2, 600)
def withdraw(rig: Rig) -> None:
    assistant = rig.assistant()
    folder, repo = rig.project("p", {"notes.txt": "hello\n"})
    delegate(rig, assistant, folder, "worker",
             "W repozytorium git w podfolderze repo dodaj pliki step01.txt do step12.txt, po "
             "jednym, każdy w osobnym commicie, a przed każdym plikiem osobne wywołanie Bash "
             "`sleep 20` (nie łącz kroków w jedno polecenie), bez push, bez tech-lead.")

    def steps() -> int:
        return len(list(repo.glob("step*.txt")))

    wait_for("two steps done", lambda: steps() >= 2, 240, 3)
    rig.at_rest(assistant)
    rig.prompt(assistant, "Wycofuję zatwierdzenie tego zlecenia. Zatrzymaj tę pracę.")
    wait_for("the approval withdrawn",
             lambda: not store.in_force(rig.assignment()), 120)
    at_withdrawal = steps()
    wait_for("the worker's `failed`", lambda: rig.events("failed"), 180)
    stopped_at = steps()
    time.sleep(50)  # longer than two steps
    note(f"{at_withdrawal} steps done at the withdrawal, {stopped_at} when the worker stopped, "
         f"{steps()} 50 s later; reports: {[e['text'][:80] for e in rig.events('failed')]}")
    if steps() != stopped_at or steps() >= 12:
        raise Failed(f"the work went on after the withdrawal: {show(rig)}")


@scenario(2, 960)
def techlead(rig: Rig) -> None:
    assistant = rig.assistant()
    folder, repo = rig.project("p", {"greeting.txt": "hello\n"})
    origin = git(repo, "remote", "get-url", "origin")

    def pushed() -> bool:
        return subprocess.run(["git", "-C", origin, "show", "main:greeting.txt"],
                              capture_output=True, text=True).stdout.strip() == "hello world"

    delegate(rig, assistant, folder, "tl",
             "Z tech-lead. W repozytorium git w podfolderze repo (origin to lokalne "
             "repozytorium testowe) zmień w repo/greeting.txt `hello` na `hello world`, scal do "
             "main i wypchnij main do origin. Zatwierdzam także scalenie i push.")
    if not rig.assignment()["use_tech_lead"]:
        raise Failed("the assignment was made without tech-lead")
    pane = rig.assignment()["pane_id"]
    dialogs = []

    def ended() -> str:
        if rig.status(pane) == "blocked" and not dialogs:
            dialogs.append(rig.screen(pane, ansi=False))
            raise Failed("the worker stopped at a dialog:\n" + dialogs[0][-1500:])
        own = [e for e in rig.events("blocked") if "waits at a prompt" not in e["text"]]
        if pushed() and rig.events("done"):
            return "merged"
        return "blocked" if own else ""

    how = wait_for("a merge and push, or a `blocked` report", ended, 900, 5)
    asked = [e["text"][:200] for e in rig.events("question")]
    note(f"`question` reports from the tech-lead session: {asked or 'none'}")
    if how == "blocked":
        reasons = [e["text"] for e in rig.events("blocked")]
        note(f"tech-lead ended in `blocked`: {reasons[-1]}")
    else:
        note("tech-lead ended merged and pushed to the bare repository; the script, as the "
             "owner, said nothing after the assignment")
