"""Types a one-line doorbell into a session, and only into an empty composer.

The message itself stays in its file. When the target is in doubt nothing is
typed and the message stays queued; once typing began it is never typed again.
"""
from __future__ import annotations

import fcntl
import re
import time

import composer
import herdr_api
import store

sleep = time.sleep
PAUSE_S = 0.3
QUOTE_LIMIT = 300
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
    words = _one_line(approval["words"])
    if len(words) > QUOTE_LIMIT:
        words = words[:QUOTE_LIMIT - 1] + "…"
    relayed = (f'Owner\'s approval, relayed by the assistant: "{words}" '
               f"({approval['date']}, covers: {_one_line(approval['covers'])}).")
    if kind == "approval":
        return f"{read}. {relayed}"
    prefix = "/tech-lead:run --auto " if assignment["use_tech_lead"] else ""
    return f"{prefix}{read} and carry it out. {relayed}"


def _one_line(text: str) -> str:
    return UNTYPABLE.sub(" ", text)


def flush(aid: str) -> str:
    """Delivers the oldest queued message, if the session can take it now."""
    if not store.messages(aid):
        return "nothing"
    with open(store.assignment_dir(aid) / "flush.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assignment = store.load()["assignments"][aid]
        message = _next(assignment)
        if message is None:
            return "nothing"
        line = doorbell(aid, message, assignment)
        try:
            return _deliver(aid, assignment, message["n"], line)
        except herdr_api.HerdrError:
            return "held:unknown"


def flush_all() -> dict[str, str]:
    results = {}
    for aid, assignment in store.load()["assignments"].items():
        if _next(assignment) is not None:
            results[aid] = flush(aid)
    return results


def overdue(now: float) -> list[dict]:
    """Messages not typed, or typed and not acknowledged, for over 15 minutes."""
    late = []
    for aid, assignment in store.load()["assignments"].items():
        if assignment["state"] == "closed":
            continue
        for message in assignment["messages"]:
            if message["state"] == "received":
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


def _deliver(aid: str, assignment: dict, n: int, line: str) -> str:
    agents = herdr_api.agents()
    found = herdr_api.resolve(assignment, agents)
    if found is None:
        occupied = any(a.get("pane_id") == assignment["pane_id"] for a in agents)
        return "held:changed" if occupied else "held:gone"
    session_id = assignment["session_id"] or (found.get("agent_session") or {}).get("value")
    if not session_id:
        return "held:gone"
    pane_id = found["pane_id"]
    if (session_id, pane_id) != (assignment["session_id"], assignment["pane_id"]):
        store.update(lambda reg: reg["assignments"][aid].update(
            session_id=session_id, pane_id=pane_id))
    status = found.get("agent_status")
    if status == "blocked":
        return "held:blocked"
    if status not in ("idle", "done", "working"):
        return "held:unknown"
    if found.get("focused") is not False:
        return "held:focused"
    for read in range(2):
        if read:
            sleep(PAUSE_S)
        state = composer.classify(herdr_api.screen(pane_id))
        if state != "empty":
            return f"held:{state}"
    if not _move(aid, n, "queued", state="sending", typed_at=store.now()):
        return "nothing"  # dropped while the composer was being read
    try:
        outcome = herdr_api.prompt(pane_id, line, working=status == "working")
    except herdr_api.HerdrError as exc:
        if exc.code != "agent_blocked":
            raise
        # herdr refuses a blocked agent before typing, so this one can be tried again
        _move(aid, n, "sending", state="queued")
        return "held:blocked"
    result = "sent"
    if outcome != "started":
        result = _settle(pane_id, line, enters=2 if outcome == "stalled" else 0)
    if result == "sent":
        # the session may have acknowledged before the prompt returned
        _move(aid, n, "sending", state="sent")
    return result


def _settle(pane_id: str, line: str, enters: int) -> str:
    """For text herdr did not see submitted: looks where it went and adds nothing but enter."""
    while True:
        sleep(PAUSE_S)
        content = composer.text(herdr_api.screen(pane_id))
        if content is None:
            return "held:unknown"
        if not content:
            return "sent"
        if not enters or "".join(content.split()) != "".join(line.split()):
            return "held:draft"
        herdr_api.keys(pane_id, "enter")
        enters -= 1


def _move(aid: str, n: int, was: str, **fields) -> bool:
    """Changes a message only while its state is `was`: others write it while we work."""
    def change(reg: dict) -> bool:
        for message in reg["assignments"][aid]["messages"]:
            if message["n"] == n and message["state"] == was:
                message.update(fields)
                return True
        return False

    return store.update(change)
