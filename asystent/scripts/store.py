"""The assistant's register and event log, on disk only."""
from __future__ import annotations

import fcntl
import json
import os
import shlex
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Iterator, TypeVar

T = TypeVar("T")

REPORT_STATES = {
    "received": "working", "progress": "working", "question": "waiting",
    "blocked": "waiting", "paused": "waiting", "done": "done", "failed": "failed",
}
CONDITION_KINDS = ("pane_blocked", "pane_closed", "quiet", "undelivered", "pause_check", "changed")
WAKE_KINDS = ("question", "blocked", "done", "failed", "unexpected") + CONDITION_KINDS
# these change nothing in an assignment: the owner's words behind a key pressed in a
# dialog, and a report from a session that is not the assignment's
RECORD_KINDS = ("answer", "unexpected")
MESSAGE_KINDS = ("brief", "adoption", "message", "approval")
NOTE_KINDS = ("decision", "order")
# an adoption's text says it itself
ACKNOWLEDGE = """

Acknowledge this message first: `{launcher} report {aid} received '<one line>' --message {n}`
"""
APPROVAL_SECTION = """

## Owner's approval, relayed by the assistant

Date: {date}
Covers: {covers}
Words:

{words}
"""


class StoreError(Exception):
    pass


def now() -> float:
    return time.time()


def state_dir() -> Path:
    return Path(os.environ.get("ASYSTENT_HOME") or Path.home() / ".local/state/asystent")


def assignment_dir(aid: str) -> Path:
    return state_dir() / "assignments" / aid


def private_dir(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def _write(path: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def load() -> dict:
    try:
        text = (state_dir() / "register.json").read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"assistant": None, "assignments": {}, "watcher": None,
                "woken": {}, "acked": [], "applied": 0}
    try:
        return json.loads(text)
    except ValueError as error:
        raise StoreError(f"register is not valid JSON: {error}") from error


@contextmanager
def _locked() -> Iterator[None]:
    with open(private_dir(state_dir()) / "lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def update(fn: Callable[[dict], T]) -> T:
    """Runs fn on the register under the lock; nothing is saved if it raises. Not reentrant."""
    with _locked():
        reg = load()
        _apply_pending(reg)
        result = fn(reg)
        _write(state_dir() / "register.json",
               json.dumps(reg, ensure_ascii=False, indent=2) + "\n")
        return result


def _assignment(reg: dict, aid: str) -> dict:
    try:
        return reg["assignments"][aid]
    except KeyError:
        raise StoreError(f"unknown assignment: {aid}") from None


def _check_kind(kind: str, known) -> None:
    if kind not in known:
        raise StoreError(f"unknown kind: {kind}")


def new_assignment(title: str, project: str, words: str, use_tech_lead: bool = False,
                   adopted: bool = False) -> str:
    def add(reg: dict) -> str:
        aid = f"A{len(reg['assignments']) + 1}"
        reg["assignments"][aid] = {
            "title": title, "project": project, "words": words, "state": "draft",
            "agent": None, "session_id": None, "pane_id": None, "adopted": adopted,
            "use_tech_lead": use_tech_lead, "approvals": [], "questions": [], "notes": [],
            "messages": [], "stage": "", "waits_for": "", "created": now(), "last_report": None,
        }
        return aid

    return update(add)


def approve(aid: str, words: str, covers: str) -> None:
    def add(reg: dict) -> None:
        assignment = _assignment(reg, aid)
        if not words.strip() or not covers.strip():
            raise StoreError("an approval needs the owner's words and what they cover")
        date = time.strftime("%Y-%m-%d", time.localtime(now()))
        assignment["approvals"].append({"words": words, "date": date, "covers": covers})
        if assignment["state"] == "draft":
            assignment["state"] = "approved"

    update(add)


def in_force(assignment: dict) -> list[dict]:
    """The approvals the owner has not withdrawn."""
    return [a for a in assignment["approvals"] if "withdrawn" not in a]


def _withdraw(assignment: dict,
              covered: Callable[[dict], bool]) -> tuple[list[dict], list[dict]]:
    """Withdraws the approvals `covered` picks, and every message still waiting with one.

    Returns the messages dropped for that, and those typed or being typed with one.
    """
    date = time.strftime("%Y-%m-%d", time.localtime(now()))
    for approval in filter(covered, assignment["approvals"]):
        approval.setdefault("withdrawn", date)
    dropped, typed = [], []
    for message in assignment["messages"]:
        if message["state"] == "dropped" or "approval" not in message \
                or not covered(message["approval"]):
            continue
        message["approval"]["withdrawn"] = date
        if message["state"] == "queued":
            message["state"] = "dropped"
            dropped.append(message)
        else:
            typed.append(message)
    if assignment["state"] == "approved" and not in_force(assignment):
        assignment["state"] = "draft"
    return dropped, typed


def _drop_queued(assignment: dict, keep: tuple[str, ...] = ()) -> list[dict]:
    queued = [m for m in assignment["messages"]
              if m["state"] == "queued" and m["kind"] not in keep]
    for message in queued:
        message["state"] = "dropped"
    return queued


def withdraw(aid: str) -> tuple[list[dict], list[dict]]:
    """Takes back every approval of the assignment and drops every waiting message that orders
    work: an adoption only says how to report, which the session still has to be able to do.

    Returns the messages dropped, and those typed or being typed with an approval.
    """
    def take_back(reg: dict) -> tuple[list[dict], list[dict]]:
        assignment = _assignment(reg, aid)
        dropped, typed = _withdraw(assignment, lambda approval: True)
        dropped += _drop_queued(assignment, keep=("adoption",))
        for message in assignment["messages"]:
            # claimed but perhaps not typed yet: the delivery then drops it
            if message["state"] == "sending" and message["kind"] != "adoption":
                message["withdrawn"] = True
        return sorted(dropped, key=lambda m: m["n"]), typed

    return update(take_back)


def close_assignment(aid: str) -> list[dict]:
    """Closes it; returns the messages that will now never be typed."""
    def close(reg: dict) -> list[dict]:
        assignment = _assignment(reg, aid)
        assignment["state"] = "closed"
        return _drop_queued(assignment)

    return update(close)


def note(aid: str, kind: str, text: str) -> None:
    _check_kind(kind, NOTE_KINDS)
    update(lambda reg: _assignment(reg, aid)["notes"].append(
        {"kind": kind, "text": text, "time": now()}))


def _events() -> list[dict]:
    try:
        raw = (state_dir() / "events.jsonl").read_bytes()
    except FileNotFoundError:
        return []
    events = []
    for line in raw.split(b"\n"):
        try:
            events.append(json.loads(line.decode("utf-8")))
        except ValueError:
            continue  # empty, or cut off by a writer that died
    return events


def _append_event(event: dict) -> None:
    with open(state_dir() / "events.jsonl", "a+b") as log:
        line = (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
        if log.tell():
            log.seek(-1, os.SEEK_END)
            if log.read(1) != b"\n":
                line = b"\n" + line
        log.write(line)
        log.flush()
        os.fsync(log.fileno())


def _apply_report(assignment: dict, event: dict) -> None:
    if assignment["state"] == "closed":
        return
    kind, text = event["kind"], event["text"]
    assignment["state"] = REPORT_STATES[kind]
    assignment["last_report"] = {k: event[k] for k in ("seq", "time", "kind", "text", "file")}
    if kind == "question":
        assignment["questions"].append({"seq": event["seq"], "text": text, "answered_at": None})
    elif kind == "progress":
        assignment["stage"] = text
    assignment["waits_for"] = text if kind == "paused" else ""


def _apply_pending(reg: dict) -> None:
    """Applies what a writer that died between the log and the register left out."""
    for event in _events():
        if event["seq"] <= reg["applied"]:
            continue
        assignment = reg["assignments"].get(event["aid"])
        if event["kind"] in REPORT_STATES and assignment:
            _apply_report(assignment, event)
        reg["applied"] = event["seq"]


def add_event(aid: str | None, kind: str, text: str, file: str | None = None,
              pane: str | None = None, key: str | None = None) -> int:
    _check_kind(kind, (*REPORT_STATES, *CONDITION_KINDS, *RECORD_KINDS))

    def add(reg: dict) -> int:
        assignment = None
        if aid is not None or kind in REPORT_STATES:
            assignment = _assignment(reg, aid)
        events = _events()
        if key is not None:
            for event in events:
                if event["key"] == key:
                    return event["seq"]
        # the log can be shorter than the register after a power loss
        last = max([reg["applied"], *reg["acked"], *map(int, reg["woken"]),
                    *(e["seq"] for e in events)])
        event = {"seq": last + 1, "time": now(),
                 "aid": aid, "kind": kind, "text": text, "file": file, "pane": pane, "key": key}
        _append_event(event)
        if kind in REPORT_STATES:
            _apply_report(assignment, event)
        reg["applied"] = event["seq"]
        return event["seq"]

    return update(add)


def unacked() -> list[dict]:
    reg = load()
    acked = set(reg["acked"])
    return [{**event, "woken_at": reg["woken"].get(str(event["seq"]))}
            for event in _events() if event["seq"] not in acked]


def mark_woken(seqs: list[int], now: float) -> None:
    update(lambda reg: reg["woken"].update({str(seq): now for seq in seqs}))


def ack(seq: int) -> None:
    def add(reg: dict) -> None:
        acked = set(reg["acked"])
        acked.update(
            e["seq"] for e in _events()
            if e["seq"] <= seq and (str(e["seq"]) in reg["woken"] or e["kind"] not in WAKE_KINDS))
        reg["acked"] = sorted(acked)

    update(add)


def unanswered(assignment: dict) -> list[dict]:
    return [q for q in assignment["questions"] if q["answered_at"] is None]


def open_questions(aid: str) -> list[dict]:
    return unanswered(_assignment(load(), aid))


def answer_question(aid: str, seq: int) -> None:
    def answer(reg: dict) -> None:
        for question in _assignment(reg, aid)["questions"]:
            if question["seq"] == seq:
                question["answered_at"] = now()
                return
        raise StoreError(f"{aid} has no question {seq}")

    update(answer)


def add_message(aid: str, kind: str, text: str) -> dict:
    _check_kind(kind, MESSAGE_KINDS)

    def add(reg: dict) -> dict:
        assignment = _assignment(reg, aid)
        if assignment["state"] == "closed":
            raise StoreError(f"{aid} is closed")
        relayed = {}
        if kind in ("brief", "approval"):
            approvals = in_force(assignment)
            if not approvals:
                raise StoreError(f"{aid} has no approval in force to relay with its {kind}")
            # an approval covers what it was given for, not what is approved later
            relayed = {"approval": dict(approvals[-1])}
        messages = assignment["messages"]
        n = len(messages) + 1
        if kind == "brief":
            # this brief carries the approval, so none that still waits is typed beside it
            for message in messages:
                if message["kind"] == "approval" and message["state"] == "queued":
                    message.update(state="dropped", overtaken=n)
        body = text if text.endswith("\n") else text + "\n"
        if kind != "adoption":
            # without it a message stays unacknowledged and is reported as undelivered
            launcher = shlex.quote(str(state_dir().absolute() / "bin" / "asystent"))
            body = body.rstrip("\n") + ACKNOWLEDGE.format(launcher=launcher, aid=aid, n=n)
        if relayed:
            # the typed quote may be cut, so the file always holds all of it
            body = body.rstrip("\n") + APPROVAL_SECTION.format(**relayed["approval"])
        private_dir(state_dir() / "assignments")
        path = private_dir(assignment_dir(aid)) / f"{n}-{kind}.md"
        _write(path, body)
        message = {"n": n, "kind": kind, "path": str(path.absolute()), "state": "queued",
                   "queued_at": now(), **relayed}
        messages.append(message)
        return message

    return update(add)


def messages(aid: str) -> list[dict]:
    return _assignment(load(), aid)["messages"]


def set_message(aid: str, n: int, **fields) -> None:
    def change(reg: dict) -> None:
        for message in _assignment(reg, aid)["messages"]:
            if message["n"] == n:
                message.update(fields)
                return
        raise StoreError(f"{aid} has no message {n}")

    update(change)


def overtaken(message: dict, messages: list[dict]) -> bool:
    """Whether a brief written after this approval message carries its approval."""
    return message["kind"] == "approval" and any(
        m["kind"] == "brief" and m["n"] > message["n"] and m["state"] != "dropped"
        for m in messages)


def _without_brief(assignment: dict) -> list[dict]:
    """Settles the approval messages around a brief just taken back.

    With another brief left, those no brief overtakes any more wait again. With none, no approval is typed on
    its own: the next brief carries it. Returns the messages dropped for that.
    """
    messages = assignment["messages"]
    approvals = [m for m in messages if m["kind"] == "approval"]
    if any(m["kind"] == "brief" and m["state"] != "dropped" for m in messages):
        for message in approvals:
            if message["state"] == "dropped" and "overtaken" in message \
                    and message["approval"] in in_force(assignment) \
                    and not overtaken(message, messages):
                message["state"] = "queued"
        return []
    waiting = [m for m in approvals if m["state"] == "queued"]
    for message in waiting:
        message["state"] = "dropped"
    return waiting


def drop_message(aid: str, n: int) -> tuple[dict, list[dict], list[dict]]:
    """Takes back a message that has not been typed yet; an approval message, its approval too.

    Returns the message, the others dropped with it and those already typed with its approval.
    A brief takes with it the approval messages that would be left without any brief.
    """
    def drop(reg: dict) -> tuple[dict, list[dict], list[dict]]:
        assignment = _assignment(reg, aid)
        for message in assignment["messages"]:
            if message["n"] == n and message["state"] == "queued":
                message["state"] = "dropped"
                if message["kind"] == "brief":
                    return message, _without_brief(assignment), []
                if message["kind"] != "approval":
                    return message, [], []
                relayed = message["approval"]
                return (message, *_withdraw(assignment, lambda approval: all(
                    approval[key] == relayed[key] for key in ("words", "date", "covers"))))
        raise StoreError(f"{aid} has no queued message {n}")

    return update(drop)
