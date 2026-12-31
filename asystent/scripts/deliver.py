"""Types a one-line doorbell into a session, and only into an empty composer.

The message itself stays in its file. When the target is in doubt nothing is
typed and the message stays queued; once typing began it is never typed again.
"""
from __future__ import annotations

import fcntl
import re
import time
import unicodedata
from contextlib import contextmanager
from typing import Iterator

import composer
import herdr_api
import store

sleep = time.sleep
PAUSE_S = 0.3
# Claude Code 2.1.358 shows a paste above 800 UTF-16 units as `[Pasted text #N]`, and left
# unsubmitted that cannot be told from the owner's own paste, so it would never get its Enter.
# Only an approval's quotes are cut: the rest of a line varies with the state directory alone,
# and one of several hundred characters passes the limit whatever is cut.
LINE_LIMIT = 700
CUT_NOTE = (" [Cut: the missing part may limit this approval. Read the whole file before doing "
            "anything under it.]")
OVERDUE_S = 15 * 60
# A control character acts as a key in a terminal, and the doorbell is one line.
UNTYPABLE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+")


def doorbell(aid: str, message: dict, assignment: dict) -> str:
    kind = message["kind"]
    read = f"[asystent {aid}/{message['n']}] Read {message['path']}"
    if kind == "message":
        return f"{read} and act on it."
    if kind == "adoption":
        return (f"{read}. It only asks how you report; "
                "your current work and permissions stay as they are.")
    approval = message.get("approval")
    if approval is None:
        raise store.StoreError(f"{aid}/{message['n']} carries no approval to relay")
    prefix = "/tech-lead:run --auto " if assignment["use_tech_lead"] else ""
    start = f"{read}." if kind == "approval" else f"{prefix}{read} and carry it out."

    def line(words: str, covers: str) -> str:
        return (f'{start} Owner\'s approval, relayed by the assistant: "{words}" '
                f"({approval['date']}, covers: {covers}).")

    words, covers = _one_line(approval["words"]), _one_line(approval["covers"])
    whole = line(words, covers)
    if _units(whole) <= LINE_LIMIT:
        return whole
    room = LINE_LIMIT - _units(line("", "") + CUT_NOTE)
    # the shorter quote stays whole if it fits its half, and the other takes what it leaves
    if _units(words) <= room // 2:
        words_room = _units(words)
    elif _units(covers) <= room // 2:
        words_room = room - _units(covers)
    else:
        words_room = room // 2
    return line(_cut(words, words_room), _cut(covers, room - words_room)) + CUT_NOTE


def _units(text: str) -> int:
    return len(text.encode("utf-16-le", "replace")) // 2


def _cut(text: str, limit: int) -> str:
    if _units(text) <= limit:
        return text
    text = text[:max(limit, 0)]
    while text and _units(text) >= limit:
        text = text[:-1]
    return text + "…"


def _one_line(text: str) -> str:
    """The owner's text as it is typed: one visible line that cannot close its own quotes."""
    line = UNTYPABLE.sub(" ", text).replace('"', "'")
    return "".join(c for c in line if unicodedata.category(c) != "Cf")


@contextmanager
def typing_lock(session_id: str) -> Iterator[None]:
    """One typist per session, however many assignments share it."""
    name = re.sub(r"[^\w-]", "_", session_id)
    with open(store.state_dir() / f"typing-{name}.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def flush(aid: str) -> str:
    """Delivers the oldest queued message, if the session can take it now.

    "held:unknown" means either that the message is still queued and will be
    retried, or that typing had begun: it then stays in `sending` and is never
    retried. Only the message's state tells which.
    """
    if not store.messages(aid):
        return "nothing"
    assignment = store.load()["assignments"][aid]
    if _next(assignment) is None:
        return "nothing"
    try:
        session_id = assignment["session_id"]
        if not session_id:
            held, found = _locate(assignment)
            if held:
                return held
            session_id = herdr_api.session_id(found)
        with typing_lock(session_id):
            return _deliver(aid, session_id)
    except herdr_api.HerdrError:
        return "held:unknown"


def flush_all(before_each=lambda: None) -> dict[str, str]:
    results = {}
    for aid, assignment in store.load()["assignments"].items():
        message = _next(assignment)
        if message is None:
            continue
        before_each()
        try:
            results[aid] = flush(aid)
        except Exception as error:  # one broken delivery must not stop the others
            results[aid] = "held:unknown"
            n = message["n"]
            state = next(m["state"] for m in store.messages(aid) if m["n"] == n)
            store.add_event(
                aid, "undelivered",
                f"message {n} ({message['kind']}) could not be delivered: "
                f"{type(error).__name__}: {error}", key=f"undelivered:{aid}:{n}:{state}")
    return results


def overdue(now: float, reg: dict | None = None) -> list[dict]:
    """Messages not typed, or typed and not acknowledged, for over 15 minutes."""
    late = []
    for aid, assignment in (reg or store.load())["assignments"].items():
        if assignment["state"] == "closed":
            continue
        for message in assignment["messages"]:
            if message["state"] in ("received", "dropped"):
                continue
            since = message["queued_at" if message["state"] == "queued" else "typed_at"]
            if now - since > OVERDUE_S:
                late.append({"aid": aid, **message})
    return late


def _next(assignment: dict) -> dict | None:
    """The message to type next; a closed assignment gets none."""
    if assignment["state"] == "closed":
        return None
    return next((m for m in assignment["messages"] if m["state"] == "queued"), None)


def _deliver(aid: str, session_id: str) -> str:
    """Types the next message; the caller holds the session's lock."""
    assignment = store.load()["assignments"][aid]
    message = _next(assignment)
    if message is None:
        return "nothing"
    if assignment["session_id"] not in (None, session_id):
        return "held:changed"  # rebound while we waited for the lock
    line = doorbell(aid, message, assignment)
    target = {**assignment, "session_id": session_id}
    held, found = _locate(target)
    if held:
        return held
    pane_id = target["pane_id"] = found["pane_id"]
    if (session_id, pane_id) != (assignment["session_id"], assignment["pane_id"]):
        store.update(lambda reg: reg["assignments"][aid].update(
            session_id=session_id, pane_id=pane_id))
    held = _refusal(found) or _composer_refusal(pane_id)
    if held:
        return held
    sleep(PAUSE_S)
    held = _composer_refusal(pane_id)
    if held:
        return held
    n = message["n"]
    if not _move(aid, n, "queued", state="sending", typed_at=store.now()):
        return "nothing"  # dropped while the composer was being read
    # The claim can be slow. Look again, and put nothing slow between this and typing.
    try:
        held, found = _recheck(target)
        held = held or _composer_refusal(pane_id)
    except herdr_api.HerdrError:
        held = "held:unknown"
    # the approval can be withdrawn while herdr answers, so this is looked at last
    found_now = store.messages(aid)
    if any(m["n"] == n and (_withdrawn(m) or store.overtaken(m, found_now)) for m in found_now):
        held = "nothing"
    if held:
        _move(aid, n, "sending", state="queued")
        return held
    working = found["agent_status"] == "working"
    try:
        outcome = herdr_api.prompt(pane_id, line, working=working)
    except herdr_api.HerdrError as exc:
        if exc.code != "agent_blocked":
            raise
        # herdr refuses a blocked agent before typing, so this one can be tried again
        _move(aid, n, "sending", state="queued")
        return "held:blocked"
    result = "sent"
    if outcome != "started":
        result = _settle(target, line, enters=2 if outcome == "stalled" else 0)
    if result == "sent":
        # the session may have acknowledged before the prompt returned
        _move(aid, n, "sending", state="sent")
    return result


def _locate(assignment: dict) -> tuple[str, dict]:
    """("", the assignment's live agent), or (why there is none, {})."""
    agents = herdr_api.agents()
    found = herdr_api.resolve(assignment, agents)
    if found is None:
        occupied = any(a.get("pane_id") == assignment["pane_id"] for a in agents)
        return "held:changed" if occupied else "held:gone", {}
    if not (assignment["session_id"] or herdr_api.session_id(found)):
        return "held:gone", {}
    return "", found


def _refusal(found: dict) -> str:
    """Why this agent must not be typed into now, or ""."""
    status = found.get("agent_status")
    if status == "blocked":
        return "held:blocked"
    if status not in ("idle", "done", "working"):
        return "held:unknown"
    if found.get("focused") is not False:
        return "held:focused"
    return ""


def _recheck(target: dict) -> tuple[str, dict]:
    """The session again: still in the same pane and still open to typing."""
    held, found = _locate(target)
    if not held and found["pane_id"] != target["pane_id"]:
        held = "held:changed"
    return held or _refusal(found), found


def _composer_refusal(pane_id: str) -> str:
    state = composer.classify(herdr_api.screen(pane_id))
    return "" if state == "empty" else f"held:{state}"


def _settle(target: dict, line: str, enters: int) -> str:
    """For text herdr did not see submitted: looks where it went and adds nothing but enter."""
    while True:
        sleep(PAUSE_S)
        held = _recheck(target)[0] if enters else ""
        content = composer.text(herdr_api.screen(target["pane_id"]))
        if content is None:
            return held or "held:unknown"
        if not content:
            return "sent"
        if not enters or "".join(content.split()) != "".join(line.split()):
            return "held:draft"
        if held:
            return held
        herdr_api.keys(target["pane_id"], "enter")
        enters -= 1


def _withdrawn(message: dict) -> bool:
    """Whether the owner has taken back this message, or the approval it carries."""
    return "withdrawn" in message or "withdrawn" in message.get("approval", {})


def _move(aid: str, n: int, was: str, **fields) -> bool:
    """Changes a message only while its state is `was`: others write it while we work."""
    def change(reg: dict) -> bool:
        for message in reg["assignments"][aid]["messages"]:
            if message["n"] == n and message["state"] == was:
                message.update(fields)
                # put back by a delivery, it must not wait to be typed again
                if message["state"] == "queued":
                    if store.overtaken(message, reg["assignments"][aid]["messages"]):
                        message.update(state="dropped", overtaken=max(
                            m["n"] for m in reg["assignments"][aid]["messages"]
                            if m["kind"] == "brief" and m["state"] != "dropped"))
                    elif _withdrawn(message):
                        store.mark_dropped(reg["assignments"][aid], message)
                return True
        return False

    return store.update(change)
