"""What each command does. The output is read by the assistant's model or a worker's, so it
is English; `table` and `machine` are for the owner and come from `view`.
"""
from __future__ import annotations

import os
import re
import select
import shlex
import sys
import termios
import time
import tty
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import deliver
import herdr_api
import notifier
import role
import sessions
import store
import view
import waiter

sleep = time.sleep
FOLLOW_S = 5
UNWATCHED_AGAIN_S = 10 * 60
STAGE_WIDTH = 40
# every report is read again on each change of the register, and shown in the digest
REPORT_LIMIT = 4000
TAG_LIMIT = 200
PANE_WIDTH = 40
NO_NOTIFICATIONS = (f"Desktop notifications do not work here: {notifier.SYSTEM_PYTHON} with gi "
                    "(python3-gi) is missing.")
COMMIT = re.compile(r"(?<![0-9A-Za-z])[0-9a-fA-F]{7,40}(?![0-9A-Za-z])")
APPROVAL = """# {aid} {title}: an approval

The owner approved what is quoted below. The assistant, another Claude session, relays it.
"""


def run(args) -> None:
    if args.command in ASSISTANT_ONLY:
        role.require()
    COMMANDS[args.command](args)


def _assignment(aid: str) -> dict:
    """Read before anything is recorded: a closed assignment takes nothing new."""
    return sessions.open_assignment(store.load(), aid)


def _text(args) -> str:
    text = args.text if args.file is None else Path(args.file).read_text(encoding="utf-8")
    if not text.strip():
        raise role.Refused("the message is empty")
    return text


def _deliver(aid: str, n: int) -> None:
    """Flushes once and says what became of message `n`, or of the one still ahead of it."""
    ahead = next((m["n"] for m in store.messages(aid)
                  if m["state"] == "queued" and m["n"] < n), None)
    result = deliver.flush(aid)
    held = result[len("held:"):] if result.startswith("held:") else None
    states = {m["n"]: m["state"] for m in store.messages(aid)}
    if ahead:
        _say(aid, ahead, states[ahead], held)
        if states[n] == "queued":
            print(f"message {aid}/{n} is queued behind it.")
            return
    _say(aid, n, states[n], held)


def _say(aid: str, n: int, state: str, held: str | None) -> None:
    """Worded from the message's state: the waiter may have typed it meanwhile."""
    name = f"message {aid}/{n}"
    if state == "queued":
        why = f" (held: {held})" if held else ""
        print(f"{name} is not typed{why}; it stays queued and will be retried.")
    elif state == "sending" and held:
        print(f"{name} is held ({held}) after typing began: it will NOT be retried; "
              "look at the session's tab.")
    elif state == "sending":
        print(f"{name}: typing began and is not confirmed; it will not be retried; "
              "if it stays so, look at the tab.")
    elif state == "dropped":
        print(f"{name} was dropped and will not be typed.")
    else:
        print(f"{name} typed into the session.")


def start(args) -> None:
    previous = role.take()
    print(f"Wrote {role.write_launcher()}")
    try:
        notifier.start()
    except Exception as error:  # the role is taken: the rest has to be said
        print(f"The notifier did not start ({view.one_line(str(error), 200)}).")
    print("This session is the assistant.\n")
    if not notifier.can_run():
        print(f"{NO_NOTIFICATIONS}\n")
    reg = store.load()
    if previous and not role.tell_takeover(reg["assistant"]):
        print("The owner could not be notified of the takeover.\n")
    agents = herdr_api.agents()
    print(view.digest(reg, agents, store.now()))
    found = view.unadopted(reg, agents)
    if found:
        print("\nSessions not adopted (watched only, nothing is typed into them):")
        print("\n".join(found))
    else:
        print("\nSessions not adopted: none")


def session_start(session_id: str) -> None:
    """The assistant's memory, restored after a start, resume, `/clear` or compaction."""
    notes = ""
    try:
        role.write_launcher()  # the plugin may have been updated since `start`
    except OSError as error:
        notes += f"the launcher could not be written ({error}).\n"
    try:
        agents = herdr_api.agents()
    except herdr_api.HerdrError as error:
        agents = []
        notes += (f"herdr did not answer ({view.one_line(str(error), 200)}): the sessions "
                  "shown below are not current.\n")
    reg = store.load()
    if reg["assistant"]["session_id"] != session_id:  # `/clear`, and the write failed
        notes += ("the register could not be written, so this session is not recorded as the "
                  "assistant and nothing is watched: repair the state directory, then run "
                  "/asystent:start.\n")
    print(notes + view.digest(reg, agents, store.now()))


def new(args) -> None:
    print(store.new_assignment(args.title, os.path.abspath(args.project), args.words,
                               use_tech_lead=args.tech_lead))


def approve(args) -> None:
    assignment = _assignment(args.aid)
    store.approve(args.aid, args.words, args.covers)
    print(f"Approval recorded for {args.aid}.")
    briefs = [m["state"] for m in assignment["messages"]
              if m["kind"] == "brief" and m["state"] != "dropped"]
    # with no brief yet, the one written next carries it: a message too would order it twice
    if not briefs:
        if assignment["adopted"] or assignment["pane_id"] and not assignment.get("left_tab"):
            print(f"Nothing was typed: `brief {args.aid}` carries it to the session.")
        return
    title = view.one_line(assignment["title"], view.EVENT_WIDTH)
    message = store.add_message(args.aid, "approval", APPROVAL.format(aid=args.aid, title=title))
    if assignment["pane_id"] or briefs != ["queued"]:
        _deliver(args.aid, message["n"])
    else:
        print(f"message {args.aid}/{message['n']} queued behind the brief; it is typed after it, "
              "once the session is open.")


def brief(args) -> None:
    _assignment(args.aid)
    text = _text(args)
    if "<aid>" in text or "<state>" in text:
        raise role.Refused("the brief still has `<aid>` or `<state>`: fill in every one, also "
                           "in the report commands")
    message = store.add_message(args.aid, "brief", text)
    print(f"Wrote {message['path']}")
    for found in store.messages(args.aid):
        if found.get("overtaken") == message["n"]:
            print(f"message {args.aid}/{found['n']} (approval) dropped: this brief carries "
                  "the approval.")
    print(f"message {args.aid}/{message['n']} queued; `open` types it, "
          "or the waiter does when the session is already there.")


def open_(args) -> None:
    opened = sessions.open_session(args.aid, args.name, args.workspace, args.force)
    print(f"Session {args.name} opened in pane {opened['pane_id']} "
          f"(status {opened['status']}).")
    if opened["status"] == "blocked":
        print("It waits at a prompt only the owner can answer, in that tab.")
    if opened["dropped"]:
        print("Dropped, queued before the brief and never typed: "
              f"{view.named(args.aid, opened['dropped'])}; `send` again what still holds.")
        _say_reopened(args.aid, opened["dropped"])
    _deliver(args.aid, max(m["n"] for m in store.messages(args.aid) if m["kind"] == "brief"))


def adopt(args) -> None:
    aid = store.new_assignment(args.title, "", "")
    try:
        sessions.adopt(aid, args.target)
    except Exception:
        store.close_assignment(aid)
        raise
    print(aid)
    _deliver(aid, store.messages(aid)[0]["n"])


def rebind(args) -> None:
    sessions.rebind(args.aid, args.target)
    print(f"{args.aid} now follows the session in pane {_assignment(args.aid)['pane_id']}.")


def send(args) -> None:
    _assignment(args.aid)
    closing_only = args.text is None and args.file is None
    if closing_only and args.answers is None:
        raise role.Refused("send needs --text or --file; --answers alone closes a question")
    text = None if closing_only else _text(args)
    if args.answers is not None \
            and args.answers not in (q["seq"] for q in store.open_questions(args.aid)):
        raise role.Refused(f"{args.aid} has no open question {args.answers}")
    if closing_only:
        store.answer_question(args.aid, args.answers)
        store.note(args.aid, "decision", f"question #{args.answers} closed without a message")
        print(f"Question #{args.answers} of {args.aid} closed; nothing was typed.")
        return
    message = store.add_message(args.aid, "message", text, answers=args.answers)
    _deliver(args.aid, message["n"])
    if args.answers is None:
        for question in store.open_questions(args.aid):
            closing = f"{shlex.quote(str(role.launcher()))} send {args.aid} --answers {question['seq']}"
            print(f"{args.aid} still has open question #{question['seq']}. If your text has just "
                  f"answered it, close it, typing nothing: `{closing}`. A question kept for the "
                  "owner is closed only with the owner's answer.")


def note(args) -> None:
    _assignment(args.aid)  # the digest shows the notes of open assignments only
    store.note(args.aid, args.kind, args.text)
    print(f"Noted for {args.aid}.")


def ack(args) -> None:
    before = {e["seq"] for e in store.unacked()}
    store.ack(args.seq)
    after = {e["seq"] for e in store.unacked()}
    done = sorted(before - after)
    left = sorted(seq for seq in after if seq <= args.seq)
    if done:
        print(f"Acknowledged {_numbers(done)}.")
    if left:
        print(f"Still unacknowledged, not yet shown to you by a wake: {_numbers(left)}.")
    if not (done or left):
        print(f"Nothing to acknowledge up to {args.seq}.")


def _numbers(seqs: list[int]) -> str:
    return ", ".join(f"#{seq}" for seq in seqs)


def _say_reopened(aid: str, dropped: list[dict]) -> None:
    for line in view.reopened(aid, dropped):
        print(f"{line}.")


def drop(args) -> None:
    name = f"message {args.aid}/{args.n}"
    gone = {m["n"] for m in store.messages(args.aid) if m["state"] == "dropped"}
    try:
        message, dropped, typed = store.drop_message(args.aid, args.n)
    except store.StoreError:
        found = next((m for m in store.messages(args.aid) if m["n"] == args.n), None)
        if not found or found["state"] not in ("sending", "sent", "received"):
            raise
        kept = ""
        if "approval" in found and "withdrawn" not in found["approval"]:
            kept = (f". The approval it carries stays in force: `withdraw {args.aid}` "
                    "withdraws it")
        raise role.Refused(f"too late: {name} is {found['state']}, so it cannot be taken back; "
                           f"send a correction{kept}") from None
    print(f"{name} dropped; it will not be typed.")
    _say_reopened(args.aid, [message])
    if message["kind"] == "brief":
        print("The approval it carried stays recorded and in force; "
              f"`withdraw {args.aid}` withdraws it.")
        if dropped:
            print("Dropped with it, with no brief left to follow: "
                  f"{view.named(args.aid, dropped)}; the next brief carries the approval.")
        restored = [m for m in store.messages(args.aid)
                    if m["n"] in gone and m["state"] == "queued"]
        if restored:
            print(f"Waits again, to be typed: {view.named(args.aid, restored)}.")
    if message["kind"] != "approval":
        return
    print("The approval it carried is withdrawn: no later brief relays it.")
    if dropped:
        print(f"Dropped with it, carrying the same approval: {view.named(args.aid, dropped)}.")
    if typed:
        print(f"It is typed or being typed in {view.named(args.aid, typed)}: "
              "tell the session it no longer holds.")
    if not store.in_force(_assignment(args.aid)):
        print(f"{args.aid} has no approval in force now.")


def withdraw(args) -> None:
    _assignment(args.aid)
    dropped, typed = store.withdraw(args.aid)
    print(f"{args.aid} has no approval in force now.")
    if dropped:
        print("Dropped every waiting message that orders work, never typed: "
              f"{view.named(args.aid, dropped)}.")
        _say_reopened(args.aid, dropped)
    if typed:
        print(f"Typed or being typed: {view.named(args.aid, typed)}. `send` the session: stop, "
              "change nothing more, then report `failed` with what is left behind.")
    else:
        print("Nothing carrying an approval was typed.")


def close(args) -> None:
    dropped = store.close_assignment(args.aid)
    pane_id = store.load()["assignments"][args.aid]["pane_id"]
    if pane_id:
        try:
            herdr_api.label(pane_id, None, None)
        except herdr_api.HerdrError:
            pass  # the pane is often gone by now
    print(f"{args.aid} closed.")
    if dropped:
        print(f"Dropped, never typed: {view.named(args.aid, dropped)}.")


def dialog(args) -> None:
    shown = sessions.show_dialog(args.target)
    print(view.DATA_NOTE)
    print(f"{args.target} shows a dialog ({shown['kind']}): {view.one_line(shown['header'], 200)}")
    # indented, so that nothing in it passes for a line of this command
    print(f"    {view.verbatim(shown['question'])}")
    for option in shown["options"]:
        print(f"{option['key']}. {view.one_line(option['label'], 500)}")
        if option["description"]:
            print(f"   {view.one_line(option['description'], 2000)}")
    if shown["kind"] == "question":
        print(f"\nAnswer with: answer {args.target} --fingerprint {shown['fingerprint']} "
              '--key <number> --owner-words "<what the owner said>"')
    else:
        print(f"\nIt cannot be answered from here: run `focus {args.target}` and let the owner "
              "answer in that tab.")


def answer(args) -> None:
    sessions.answer_dialog(args.target, args.fingerprint, args.key, args.owner_words)
    print(f"Key {args.key} pressed in {args.target}.")


def notify(args) -> None:
    reg = store.load()
    assignment = sessions.known_assignment(reg, args.aid)
    if not notifier.can_run():
        raise role.Refused(NO_NOTIFICATIONS)
    title = view.one_line(assignment["title"], STAGE_WIDTH)
    # a slot of its own: the end of the assistant's turn would replace it
    notifier.show(f"Asystent: {args.aid} {title}", args.text,
                  reg["assistant"]["session_id"], f"notify {args.aid}")
    print("Notification sent.")


def report(args) -> None:
    assignment = sessions.known_assignment(store.load(), args.aid)
    if len(args.text) > REPORT_LIMIT:
        raise role.Refused(f"the text is over {REPORT_LIMIT} characters: "
                           "put the rest in a file and pass --file")
    text, tag = args.text, (args.tag or "").strip()
    if len(tag) > TAG_LIMIT:
        raise role.Refused(f"the tag is over {TAG_LIMIT} characters")
    file = os.path.realpath(args.file) if args.file else None
    if file and not os.path.isfile(file):
        raise role.Refused(f"no such file: {file}")
    if args.kind == "done" and not (file or tag or COMMIT.search(text)):
        raise role.Refused("done needs evidence: --file, --tag or a commit in the text")
    if args.message is not None:
        if args.kind != "received":
            raise role.Refused("--message goes with `received`")
        if not any(m["n"] == args.message and m["state"] not in ("queued", "dropped")
                   for m in assignment["messages"]):
            raise role.Refused(f"message {args.message} of {args.aid} was never typed")
    if tag:
        text = f"{text} (tag: {tag})"
    own_folder = str(store.assignment_dir(args.aid).absolute())
    if file and not any(sessions.inside(file, root)
                        for root in (assignment["project"], own_folder)):
        # said first, so that no cut hides it: the assistant is about to be told to open it
        text = f"(file outside the project) {text}"

    # anyone's to set, and said before the mark of an outside file, so cut to size
    pane_id = view.one_line(os.environ.get("HERDR_PANE_ID") or "", PANE_WIDTH) or None
    session_id = os.environ.get("CLAUDE_CODE_SESSION_ID")
    # a moved pane changes its id; the same session in it is no stranger
    expected = bool(pane_id) and pane_id == assignment["pane_id"] \
        or bool(session_id) and session_id == assignment["session_id"]
    kind = args.kind
    if not expected:
        # its own kind: it wakes the assistant and applies to nothing
        kind, text = "unexpected", f"(unexpected pane {pane_id or 'none'}) {kind}: {text}"
    seq = store.add_event(args.aid, kind, text, file=file, pane=pane_id)
    if expected and args.message is not None \
            and any(m["n"] == args.message and m["state"] != "received"
                    for m in assignment["messages"]):
        # where in the log it was acknowledged: a `done` before that is about earlier work
        store.set_message(args.aid, args.message, state="received", received_seq=seq)
    print(f"Recorded #{seq} for {args.aid}."
          + ("" if expected else " Marked: unexpected pane, so it changes nothing.")
          + (f" {args.aid} is closed." if assignment["state"] == "closed" else ""))

    if expected and pane_id and assignment["state"] != "closed":
        stage = args.text if args.kind == "progress" \
            else view.STATE_NAMES[store.REPORT_STATES[args.kind]]
        sessions.label(pane_id, args.aid, assignment["title"],
                       view.one_line(stage, STAGE_WIDTH))
    _tell_if_unwatched(args.aid)


def _tell_if_unwatched(aid: str) -> None:
    """With no waiter and an assistant not at work, only the owner can pick the report up."""
    reg = store.load()
    assistant, now = reg["assistant"], store.now()
    if not assistant or waiter.alive(reg, now):
        return
    try:
        found = herdr_api.resolve(assistant, herdr_api.agents())
    except herdr_api.HerdrError:
        found = None
    if found and found.get("agent_status") == "working":
        return

    def claim(reg: dict) -> bool:
        if now - reg.get("unwatched_told", 0) < UNWATCHED_AGAIN_S:
            return False
        reg["unwatched_told"] = now
        return True

    if store.update(claim):
        try:
            notifier.show(
                "Asystent", f"Raport w {aid}, a sesji nikt nie pilnuje. "
                "Napisz coś w karcie Asystenta.", assistant["session_id"], "report")
        except OSError:
            pass  # the report is recorded, which is what the worker asked for


def show(args) -> None:
    print(view.full(args.aid, sessions.known_assignment(store.load(), args.aid)))


def focus(args) -> None:
    if not args.assistant:
        sessions.bring_owner(args.target)
        return
    try:
        sessions.bring_assistant()
    except Exception as error:
        # herdr's key runs this with no terminal: the error line would go to a log only
        if os.environ.get("HERDR_PLUGIN_ACTION_ID"):
            reason = "działa w innej sesji herdr." if str(error) == sessions.ELSEWHERE \
                else view.one_line(str(error), 200)
            role.tell("", f"Nie udało się przejść do asystenta: {reason}", "focus")
        raise


@contextmanager
def _single_keys() -> Iterator[bool]:
    """Keys arrive without Enter and unechoed; False when there is no keyboard."""
    if not sys.stdin.isatty():
        yield False
        return
    before = termios.tcgetattr(sys.stdin)
    tty.setcbreak(sys.stdin, termios.TCSANOW)
    try:
        yield True
    finally:
        termios.tcsetattr(sys.stdin, termios.TCSADRAIN, before)


def _asked_to_close(keyboard: bool) -> bool:
    """Waits for the next frame of the table; `q` or a closed terminal ends it."""
    if not keyboard:
        sleep(FOLLOW_S)
        return False
    if not select.select([sys.stdin], [], [], FOLLOW_S)[0]:
        return False
    typed = os.read(sys.stdin.fileno(), 1024)
    return not typed or b"q" in typed


def table(args) -> None:
    def current() -> str:
        return view.table(store.load(), herdr_api.agents(), store.now())

    if not args.follow:
        print(current())
        return
    with _single_keys() as keyboard:
        while True:
            try:
                text = current()
            except (herdr_api.HerdrError, store.StoreError) as error:
                text = f"error: {view.one_line(str(error), 200)}"
            print(f"\033[H\033[2J{text}", flush=True)
            try:
                if _asked_to_close(keyboard):
                    return
            except KeyboardInterrupt:
                return


def machine(args) -> None:
    print(view.machine())


COMMANDS = {
    "start": start, "new": new, "approve": approve, "brief": brief, "open": open_,
    "adopt": adopt, "rebind": rebind, "send": send, "note": note, "ack": ack, "close": close,
    "drop": drop, "withdraw": withdraw,
    "dialog": dialog, "answer": answer, "notify": notify, "report": report, "show": show,
    "focus": focus, "table": table, "machine": machine,
}
ASSISTANT_ONLY = ("new", "approve", "brief", "open", "adopt", "rebind", "send", "note", "ack",
                  "close", "drop",
                  "withdraw", "dialog", "answer", "notify")
