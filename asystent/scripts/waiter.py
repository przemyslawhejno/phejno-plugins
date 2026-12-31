"""Waits outside the model and says when the assistant has to be woken, and why.

Run by an `asyncRewake` hook: a result of (2, text) wakes the idle assistant with
the text, (0, "") lets the hook end quietly. Every cause of a wake is an event in
the log, so it outlives the waiter that saw it; only the waiter's own troubles,
herdr not answering and a failure, are told without one.
"""
from __future__ import annotations

import fcntl
import os
import time
import traceback
import uuid
from contextlib import contextmanager
from typing import Iterator

import deliver
import herdr_api
import notifier
import role
import store
import view
from herdr_api import Events, HerdrError

TICK_S = 1.0
COMPARE_S = 60
POLL_S = 15
FLUSH_S = 15
BEAT_S = 15
STALE_BEAT_S = 90
QUIET_S = 10 * 60
PAUSE_CHECK_S = 60 * 60
ARCHIVE_EVERY_S = 60 * 60
REWAKE_S = 5 * 60
MISSING_S = 10
# a dialog the owner is answering needs nobody, longer so in the pane they are in
DIALOG_S = 15
FOCUSED_DIALOG_S = 2 * 60
DOWN_GRACE_S = 2 * 60
DOWN_REMIND_S = 60 * 60
FORGET_FAILURE_S = 60 * 60
SESSION_TEXT = 300
STOPPED = ("idle", "done")
EXPLAINED = ("paused", "blocked", "done", "failed")
TYPED = ("sending", "sent", "received")
RETRY_ON = ("pane.agent_status_changed", "pane.focused")
LEAVE = (0, "")
RENEW = "asystent: waiter renewal; no action needed, end the turn so that a new waiter starts."


def _condition(kind: str, key: str, aid: str | None, pane: str | None, text: str) -> dict:
    return {"key": key, "kind": kind, "aid": aid, "pane": pane, "text": text}


def _place(agent: dict) -> str:
    """The session and its pane: one conversation can be resumed in two, each with its number."""
    return f"{herdr_api.session_id(agent) or ''}@{agent['pane_id']}"


def _numbering(reg: dict, agent: dict) -> str:
    """Names the agent's status; herdr's number alone repeats after a restart."""
    epoch = reg.get("sessions", {}).get(_place(agent), {}).get("epoch", 0)
    return f"{epoch}:{agent.get('state_change_seq', 0)}"


def _dialog_due(reg: dict, found: dict) -> float | None:
    """When the dialog this agent is at will have stood long enough, if it is at one."""
    seen = reg.get("sessions", {}).get(_place(found))
    if not seen or not seen.get("blocked") \
            or seen["seq"] != found.get("state_change_seq", 0):
        return None
    return seen["blocked"] + (FOCUSED_DIALOG_S if found.get("focused") else DIALOG_S)


def conditions(reg: dict, agents: list[dict] | None, now: float) -> list[dict]:
    """What is wrong right now; `key` names one occurrence of it.

    With no `agents` (herdr did not answer) only what the register shows is judged.
    """
    assistant = herdr_api.resolve(reg["assistant"] or {}, agents or [])
    others = [a for a in agents or [] if a is not assistant]
    opened = {aid: a for aid, a in reg["assignments"].items() if a["state"] != "closed"}
    live = {aid: herdr_api.resolve(a, others) for aid, a in opened.items()}
    result = []
    for found in others:
        if found.get("agent") != "claude" or found.get("agent_status") != "blocked":
            continue
        due = _dialog_due(reg, found)
        if due is None or now < due:
            continue
        pane = found["pane_id"]
        aid = next((aid for aid, session in live.items() if session is found), None)
        name = found.get("name") or found.get("terminal_title_stripped") or "unnamed"
        key = f"blocked:{_place(found)}:{_numbering(reg, found)}"
        result.append(_condition("pane_blocked", key, aid, pane,
                                 f"{name} is stopped at a dialog in pane {pane}"))
    for aid, assignment in opened.items():
        found = live[aid]
        pane = found["pane_id"] if found else assignment["pane_id"]
        report = assignment["last_report"]
        session = assignment["session_id"]
        gone = reg.get("missing", {}).get(aid)
        if (agents is not None and found is None and gone and gone["session"] == session
                and now - gone["since"] >= MISSING_S):
            there = [a for a in agents if a.get("pane_id") == pane]
            # a Claude without a session id may still turn out to be the one we miss
            if not any(a.get("agent") == "claude" and not herdr_api.session_id(a) for a in there):
                kind, text = (
                    ("changed", f"another session now runs in its pane {pane}") if there else
                    ("pane_closed", f"its pane {pane} is closed or the agent in it exited"))
                key = f"gone:{aid}:{session}:{gone['episode']}"
                result.append(_condition(kind, key, aid, pane, text))
        if found and _quiet_for(reg, assignment, found, now) >= QUIET_S:
            typed = _typed(assignment)
            key = (f"quiet:{aid}:{report['seq'] if report else 0}:"
                   f"{_place(found)}:{_numbering(reg, found)}"
                   + (f":{typed:.0f}" if typed else ""))
            last = f"its last report is {report['kind']}" if report else "it never reported"
            result.append(_condition(
                "quiet", key, aid, pane,
                f"stopped for 10 minutes with nothing to explain it; {last}"))
        if report and report["kind"] == "paused":
            hours = int((now - report["time"]) // PAUSE_CHECK_S)
            if hours:
                result.append(_condition(
                    "pause_check", f"pause:{report['seq']}:{hours}", aid, pane,
                    f"paused for {hours} h, check what it waits for: {report['text']}"))
    for message in deliver.overdue(now, reg):
        aid, n = message["aid"], message["n"]
        fate = {"queued": "is not typed yet and will be retried",
                "sending": "may not have been submitted and is not retried: look at the tab",
                "sent": "was typed but not acknowledged"}[message["state"]]
        # by state: a message can fall overdue again for another reason
        key = f"undelivered:{aid}:{n}:{message['state']}"
        result.append(_condition(
            "undelivered", key, aid, reg["assignments"][aid].get("pane_id"),
            f"message {n} ({message['kind']}) {fate}, for over 15 minutes"))
    return result


def _typed(assignment: dict) -> float:
    """When something last reached the session, or 0."""
    # a queued message can carry the time of a claim that was taken back
    return max((m.get("typed_at", 0) for m in assignment["messages"] if m["state"] in TYPED),
               default=0)


def _quiet_for(reg: dict, assignment: dict, found: dict, now: float) -> float:
    """How long the session has been stopped without a word that explains it."""
    if found.get("agent_status") not in STOPPED or store.unanswered(assignment):
        return 0
    report = assignment["last_report"]
    typed = _typed(assignment)
    if report and report["kind"] in EXPLAINED and report["time"] >= typed:
        return 0
    since = max(report["time"] if report else assignment["created"], typed)
    seen = reg.get("sessions", {}).get(_place(found))
    if seen and seen["stopped"] and seen["seq"] == found.get("state_change_seq", 0):
        since = max(since, seen["stopped"])
    return now - since


def _server() -> str | None:
    """Tells one herdr server from the next: each creates its socket anew."""
    try:
        made = os.stat(herdr_api.socket_path())
    except OSError:
        return None
    return f"{made.st_ino}:{made.st_mtime_ns}"


def _observed(reg: dict, agents: list[dict], server: str | None, now: float) -> dict:
    """What has to be remembered from one reading of herdr to the next."""
    def restarted(known: dict) -> bool:
        return bool(server and known["server"] and server != known["server"])

    sessions = dict(reg.get("sessions", {}))
    for found in agents:
        if found.get("agent") != "claude":
            continue
        seq = found.get("state_change_seq", 0)
        known = sessions.get(_place(found))
        epoch, stopped, blocked = 0, None, None
        if known:
            again = seq < known["seq"] or restarted(known)
            epoch = known["epoch"] + again
            if not again and seq == known["seq"]:
                stopped, blocked = known["stopped"], known.get("blocked")
        status = found.get("agent_status")
        stopped = (stopped or now) if status in STOPPED else None
        blocked = (blocked or now) if status == "blocked" else None
        sessions[_place(found)] = {"seq": seq, "epoch": epoch, "stopped": stopped,
                                   "blocked": blocked,
                                   "server": server or (known and known["server"])}
    missing = {}
    for aid, assignment in reg["assignments"].items():
        session = assignment["session_id"]
        if assignment["state"] == "closed" or not session or herdr_api.resolve(assignment, agents):
            continue
        known = reg.get("missing", {}).get(aid)
        if not known or known["session"] != session:
            known = {"session": session, "server": server, "since": now, "episode": now}
        elif restarted(known):
            # a restarted herdr lists sessions late; the absence itself is still the same one
            known = {**known, "server": server, "since": now}
        missing[aid] = known
    # a pane gone this long is forgotten: what its numbering named has left the log by then
    live = {_place(a) for a in agents if a.get("agent") == "claude"}
    for place, known in list(sessions.items()):
        if place not in live:
            gone = known.get("gone", now)
            if now - gone > store.ARCHIVE_AFTER_S:
                del sessions[place]
            else:
                sessions[place] = {**known, "gone": gone}
    return {"sessions": sessions, "missing": missing, "herdr_down": None}


def to_wake(events: list[dict], now: float) -> list[dict]:
    """The unacknowledged events that are a reason to wake the assistant now."""
    return [e for e in events if e["kind"] in store.WAKE_KINDS
            and (e["woken_at"] is None or now - e["woken_at"] >= REWAKE_S)]


def alive(reg: dict, now: float) -> bool:
    watcher = reg["watcher"]
    return bool(watcher) and now - watcher["beat"] < STALE_BEAT_S


def pause(events: Events | None, seconds: float) -> list[dict]:
    """Waits up to `seconds` for herdr and returns every event that is there."""
    if events is None:
        time.sleep(seconds)
        return []
    found = []
    event = events.next(seconds)
    while event:
        found.append(event)
        event = events.next(0)
    return found


class _Waiter:
    def __init__(self, session_id: str, token: str, claude: int | None):
        self.session_id = session_id
        self.token = token
        self.claude = claude
        self.events: Events | None = None
        self.subscribed: set[str] = set()
        self.next_compare = self.next_flush = self.next_beat = 0.0
        self.stamp: tuple | None = None
        self.reg: dict = {}
        self.unacked: list[dict] = []

    def _read(self) -> dict:
        """The register, read again, and the unacknowledged events, only after a change."""
        stamp = store.stamp()  # before the read: what is written during it shows next time
        if stamp != self.stamp:
            self.reg = store.load()
            self.unacked = store.unacked(self.reg)
            self.stamp = stamp
        return self.reg

    def claim(self) -> bool:
        """Becomes the one waiter, unless another one of this session is at work."""
        def take(reg: dict) -> bool:
            if not self._assistants(reg):
                return False
            now = store.now()
            other = reg["watcher"]
            # a killed waiter keeps a fresh beat, so its process has to be there too
            if (other and other["token"] != self.token and other["session_id"] == self.session_id
                    and alive(reg, now) and role.process(other["pid"])):
                return False
            reg["watcher"] = {"pid": os.getpid(), "session_id": self.session_id,
                              "beat": now, "token": self.token}
            self.next_beat = now + BEAT_S
            return True

        return store.update(take)

    def release(self) -> None:
        def drop(reg: dict) -> None:
            if (reg["watcher"] or {}).get("token") == self.token:
                reg["watcher"] = None

        self._disconnect()
        try:
            store.update(drop)
        except Exception as error:  # the wake being returned matters more than the record
            _log(error)

    def _assistants(self, reg: dict) -> bool:
        assistant = reg["assistant"]
        return bool(assistant) and assistant["session_id"] == self.session_id

    def _wanted(self) -> bool:
        reg = self._read()
        if (reg["watcher"] or {}).get("token") != self.token or not self._assistants(reg):
            return False
        return not _claude_gone(self.claude)

    def beat(self) -> None:
        now = store.now()
        if now < self.next_beat:
            return

        def write(reg: dict) -> None:
            if (reg["watcher"] or {}).get("token") == self.token:
                reg["watcher"]["beat"] = now

        store.update(write)
        self.next_beat = now + BEAT_S

    def run(self, deadline: float) -> tuple[int, str]:
        while True:
            if not self._wanted():
                return LEAVE
            self.beat()
            if store.now() >= self.next_compare:
                self.compare()
            text = self.wake()  # before any delivery: a failing one must not hold reports back
            if text:
                return 2, text
            if store.now() >= deadline:
                down = self._read().get("herdr_down")
                return 2, RENEW + (" herdr still does not answer: panes are not watched."
                                   if down else "")
            if store.now() >= self.next_flush:
                deliver.flush_all(before_each=self.beat)
                self.next_flush = store.now() + FLUSH_S
            self.listen()

    def listen(self) -> None:
        try:
            events = pause(self.events, TICK_S)
        except HerdrError:
            self._disconnect()
            self.next_compare = store.now() + POLL_S
            return
        if events:
            self.next_compare = 0.0
        if any(e["event"] in RETRY_ON for e in events):
            self.next_flush = 0.0

    def _connect(self, panes: set[str]) -> bool:
        self._disconnect()
        try:
            self.events = Events(sorted(panes))
        except HerdrError:
            return False  # state is read every 15 s until herdr takes the subscription
        self.subscribed = panes
        return True

    def _disconnect(self) -> None:
        if self.events:
            self.events.close()
        self.events = None

    def compare(self) -> None:
        """Turns what is wrong into events, subscribing first so that nothing slips between."""
        reg = dict(self._read())  # what is seen now is added to it
        try:
            agents = herdr_api.agents()
            panes = {a["pane_id"] for a in agents if a.get("agent") == "claude"}
            self.subscribed &= panes  # herdr may give a closed pane's id to a new one
            if (self.events is None or panes - self.subscribed) and self._connect(panes):
                agents = herdr_api.agents()
            failure = ""
        except HerdrError as error:
            agents, failure = None, str(error)
        now = store.now()
        self.next_compare = now + (COMPARE_S if self.events and agents is not None else POLL_S)
        if agents is None:
            down = reg.get("herdr_down") or {"since": now, "told": None}
            seen = {"herdr_down": {**down, "error": failure}}
        else:
            seen = _observed(reg, agents, _server(), now)
        if any(reg.get(name) != value for name, value in seen.items()):
            store.update(lambda saved: saved.update(seen))
        reg.update(seen)
        holding = conditions(reg, agents, now)
        for found in holding:
            store.add_event(found["aid"], found["kind"], found["text"],
                            pane=found["pane"], key=found["key"])
        # without herdr it cannot be told which conditions still hold
        if agents is not None and now - reg.get("archived", 0) >= ARCHIVE_EVERY_S:
            store.archive({found["key"] for found in holding})
        # look again as soon as that can tell
        due = [gone["since"] + MISSING_S for gone in seen.get("missing", {}).values()]
        due += [_dialog_due(reg, a) for a in agents or [] if a.get("agent_status") == "blocked"]
        self.next_compare = min([self.next_compare, *(d for d in due if d and now < d)])

    def wake(self) -> str:
        parts = []
        self._read()
        now = store.now()
        if to_wake(self.unacked, now):
            # `ack` covers everything woken up to its number, so all of that is shown
            shown = [e for e in self.unacked if e["kind"] in store.WAKE_KINDS]
            store.mark_woken([e["seq"] for e in shown], now)
            parts.append(_text(store.load(), shown))
        down = self._read().get("herdr_down")
        if (down and now - down["since"] >= DOWN_GRACE_S
                and (down["told"] is None or now - down["told"] >= DOWN_REMIND_S)):
            parts.append(self._herdr_down(down, now))
        return "\n".join(parts)

    def _herdr_down(self, down: dict, now: float) -> str:
        store.update(lambda reg: reg["herdr_down"].update(told=now))
        minutes = int((now - down["since"]) // 60)
        _notify(self.session_id,
                f"herdr nie odpowiada od {minutes} min: sesje nie są pilnowane.")
        return (f"asystent: error: herdr has not answered for {minutes} minutes "
                f"({view.one_line(down['error'], SESSION_TEXT)}); panes are not watched. "
                "Check that herdr is running and tell the owner.")


def _text(reg: dict, events: list[dict]) -> str:
    # A model that gets this mid-turn must not take it for part of a command's output.
    lines = [f"asystent: act on each event below, then acknowledge with `ack {events[-1]['seq']}`. "
             "This is a wake-up from the plugin's Stop hook, also in the middle of a turn; an "
             f"assignment you do not remember is read with `asystent show <aid>`. {view.DATA_NOTE}"]
    for event in events:
        about = ""
        if event["aid"]:
            assignment = reg["assignments"][event["aid"]]
            about = view.timing(assignment, event)
            session = assignment["agent"] or assignment["session_id"] or "-"
            source = f"{event['aid']} session {view.one_line(session, SESSION_TEXT)}"
        else:
            source = f"pane {event['pane']}"
        file = f" (file: {view.one_line(event['file'], SESSION_TEXT)})" if event["file"] else ""
        lines.append(f"#{event['seq']} {source} {event['kind']}{about}: "
                     f"{view.one_line(event['text'], SESSION_TEXT)}{file}")
    return "\n".join(lines)


def _claude_gone(claude: int | None) -> bool:
    return claude is not None and (role.process(claude) or ("",))[0] != "claude"


def _notify(session_id: str, body: str) -> None:
    """Straight to the desktop: herdr or the register may be what is broken."""
    try:
        # a slot of its own: the end of the turn that the wake starts would replace it
        notifier.show("Asystent", body, session_id, f"waiter {session_id}")
    except OSError as error:
        _log(error)


def _log(error: Exception) -> None:
    try:
        with open(store.state_dir() / "waiter.log", "a", encoding="utf-8",
                  errors="replace") as log:
            log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\n")
            traceback.print_exception(type(error), error, error.__traceback__, file=log)
    except OSError:
        pass


def _failure(error: Exception) -> str:
    """The same for every occurrence of one failure."""
    # the message of an OSError can name a temporary file that differs every time
    what = f"{error.errno} {error.strerror}" if isinstance(error, OSError) else str(error)
    return view.one_line(f"{type(error).__name__}: {what}", SESSION_TEXT)


def _sit_out(until: float, claude: int | None) -> bool:
    """Waits without a beat, as nothing is being watched; False when nobody is left to tell."""
    while not _claude_gone(claude):
        if store.now() >= until:
            return True
        pause(None, TICK_S)
    return False


@contextmanager
def _only_sitter() -> Iterator[bool]:
    """False when another waiter is already dealing with a failure.

    The lock is on the state directory, as a full or read-only disk has no room for
    a lock file. A directory that cannot be opened or locked stops nobody.
    """
    alone, directory = True, None
    try:
        directory = os.open(store.state_dir(), os.O_RDONLY)
        fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        alone = False
    except OSError:
        pass
    try:
        yield alone
    finally:
        if directory is not None:
            os.close(directory)


def _failed(session_id: str, claude: int | None, error: Exception) -> tuple[int, str] | None:
    """The result to return, or None to try again: at most one wake for it in 5 minutes."""
    _log(error)
    with _only_sitter() as alone:
        if not alone:
            return LEAVE  # that one will wake, or watch again
        reason = view.one_line(f"{type(error).__name__}: {error}", SESSION_TEXT)
        failure = _failure(error)
        marker = store.state_dir() / "waiter-error"
        try:
            stamp, _, previous = marker.read_text(encoding="utf-8").partition("\n")
            told = float(stamp)
        except (OSError, ValueError):
            told, previous = 0.0, ""
        now = store.now()
        if previous != failure or now - told >= FORGET_FAILURE_S:
            _notify(session_id, f"Asystent przestał pilnować sesji: {reason}")
        elif now - told < REWAKE_S:
            return None if _sit_out(told + REWAKE_S, claude) else LEAVE
        try:
            marker.write_text(f"{now}\n{failure}", encoding="utf-8")
        except OSError:
            # unrecorded, the next waiter would wake with it at once
            if not _sit_out(now + REWAKE_S, claude):
                return LEAVE
        return 2, (f"asystent: error: the waiter failed and nothing is being watched: {reason}. "
                   f"Tell the owner and repair what it names (state directory: {store.state_dir()}, "
                   "traceback in waiter.log there); a new waiter starts when this turn ends.")


def wait(session_id: str, max_s: float = 28000) -> tuple[int, str]:
    """Watches until the assistant has to be woken (2, text) or this waiter is not needed."""
    deadline = store.now() + max_s
    token = uuid.uuid4().hex
    claude = role.claude_pid()
    while True:
        try:
            waiter = _Waiter(session_id, token, claude)
            if not waiter.claim():
                return LEAVE
            try:
                return waiter.run(deadline)
            finally:
                waiter.release()
        except Exception as error:  # whatever it is, silence would leave the assistant asleep
            result = _failed(session_id, claude, error)
            if result:
                return result
