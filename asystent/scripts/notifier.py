"""Clickable desktop notifications about Claude sessions; herdr's own cannot be clicked."""
from __future__ import annotations

import fcntl
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import herdr_api
import role
import store
from herdr_api import Events, HerdrError

BODIES = {"blocked": "Czeka na Ciebie", "done": "Skończyła turę"}
SETTLE = 1.0
RETRY = 15.0
SYSTEM_PYTHON = "/usr/bin/python3"
CHILD = Path(__file__).resolve().parent / "notify_child.py"
SCRIPT = CHILD.with_name("asystent.py")


def find(agents: list[dict], key: str) -> dict | None:
    """`key` is a session id, or a pane id for a session that had none yet."""
    return (next((a for a in agents if herdr_api.session_id(a) == key), None)
            or next((a for a in agents if a["pane_id"] == key), None))


def show(title: str, body: str, session_id: str, slot: str | None = None) -> None:
    """A click opens the session. The next notification in the same slot replaces this one;
    without a `slot` that is the session's."""
    child = subprocess.Popen(
        [SYSTEM_PYTHON, str(CHILD), session_id, title, body, *([slot] if slot else [])],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    # Reaps the child in a caller that lives on; it outlives a caller that exits.
    threading.Thread(target=child.wait, daemon=True).start()


def _turn_end_needs_owner(found: dict, agents: list[dict]) -> bool:
    """Not for the assistant's own turn, nor for delegated work it will pick up itself."""
    try:
        reg = store.load()
    except (OSError, store.StoreError):
        return True
    assistant = herdr_api.resolve(reg["assistant"] or {}, agents)
    if found is assistant:
        return False
    if not any(a["state"] != "closed" and herdr_api.resolve(a, [found])
               for a in reg["assignments"].values()):
        return True
    # it is at work between a wake and the turn's end that starts the next waiter
    if assistant and assistant.get("agent_status") == "working":
        return False
    import waiter  # which imports this module

    watcher = reg["watcher"]
    return not (waiter.alive(reg, store.now()) and role.process(watcher["pid"]))


class _Watch:
    """What was last seen survives a lost connection, so changes made meanwhile are shown."""

    def __init__(self):
        self.panes: dict[str, str] | None = None  # status by pane id, as last read
        # status by session id, kept while herdr does not list the session
        self.sessions: dict[str, str] = {}
        self.pending: dict[str, tuple[str, float]] = {}  # status and when to show it

    def compare(self, agents: list[dict]) -> None:
        panes = {}
        for agent in agents:
            pane, status = agent["pane_id"], agent.get("agent_status")
            session = herdr_api.session_id(agent)
            key = session or pane
            was = status if self.panes is None else self.sessions.get(session, self.panes.get(pane))
            if status != was:
                self.pending.pop(key, None)
                if status in BODIES:
                    self.pending[key] = (status, time.monotonic() + SETTLE)
            panes[pane] = status
            if session:
                self.sessions[session] = status
        self.panes = panes

    def show_due(self, agents: list[dict]) -> None:
        for key, (status, due) in list(self.pending.items()):
            found = find(agents, key)
            if not found:
                del self.pending[key]
                self.sessions.pop(key, None)  # not shown, so its return is news
            elif found.get("agent_status") != status:
                del self.pending[key]
            elif time.monotonic() >= due:
                del self.pending[key]
                if status == "done" and not _turn_end_needs_owner(found, agents):
                    continue
                title = found.get("name") or found.get("terminal_title_stripped") \
                    or found.get("terminal_title") or "Claude"
                try:
                    show(title, BODIES[status], herdr_api.session_id(found) or found["pane_id"])
                except OSError:
                    pass  # no process for this one; the next may get one

    def follow(self) -> None:
        """Returns when a new pane needs a subscription of its own."""
        subscribed = {a["pane_id"] for a in _claude()}
        events = Events(list(subscribed))
        try:
            while True:
                agents = _claude()
                self.compare(agents)
                self.show_due(agents)
                current = {a["pane_id"] for a in agents}
                subscribed &= current  # herdr may give a closed pane's id to a new one
                if current - subscribed:
                    return
                due = min((due for _, due in self.pending.values()), default=None)
                events.next(3600 if due is None else max(0.0, due - time.monotonic()))
        finally:
            events.close()


def _claude() -> list[dict]:
    return [a for a in herdr_api.agents() if a.get("agent") == "claude"]


def _lock_path() -> Path:
    return store.state_dir() / "notifier.lock"


def _try_lock(file) -> bool:
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def running() -> bool:
    try:
        with open(_lock_path(), "rb") as lock:
            return not _try_lock(lock)
    except FileNotFoundError:
        return False


def _version() -> str:
    """The plugin's version in the folder this code came from."""
    try:
        manifest = SCRIPT.parent.parent / ".claude-plugin" / "plugin.json"
        return json.loads(manifest.read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        return ""


def _record() -> dict | None:
    """What the running notifier wrote about itself."""
    try:
        record = json.loads(_lock_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def _outdated(record: dict) -> bool:
    script = record.get("script")
    return script != str(SCRIPT) or record.get("version") != _version() \
        or not os.path.isfile(script)


def _proven(record: dict) -> bool:
    """Whether the recorded process is still that notifier: a process id gets reused."""
    pid = record.get("pid")
    if not isinstance(pid, int) or pid <= 1 or role.started(pid) != record.get("start"):
        return False
    try:
        argv = (role.PROC / str(pid) / "cmdline").read_bytes().split(b"\0")
    except OSError:
        return False
    return b"notifier" in argv and any(os.path.basename(a) == os.fsencode(SCRIPT.name)
                                       for a in argv)


def _end(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return
    for _ in range(40):
        if not running():
            return
        time.sleep(0.05)


def start() -> None:
    """Starts the notifier detached, with its output in a log; a second one just ends.

    One left running by another folder or version of the plugin is ended first.
    """
    if running():
        record = _record()
        if not (record and _outdated(record) and _proven(record)):
            return
        _end(record["pid"])
    with open(store.private_dir(store.state_dir()) / "notifier.log", "a") as log:
        child = subprocess.Popen(
            [sys.executable, str(SCRIPT), "notifier"], stdin=subprocess.DEVNULL,
            stdout=log, stderr=log, start_new_session=True)
    threading.Thread(target=child.wait, daemon=True).start()


def can_run() -> bool:
    """Whether a notification can be shown here."""
    try:
        return not subprocess.run([SYSTEM_PYTHON, "-c", "from gi.repository import Gio, GLib"],
                                  capture_output=True, timeout=30).returncode
    except (OSError, subprocess.TimeoutExpired):
        return False


def run() -> int:
    if not can_run():
        print(f"error: {SYSTEM_PYTHON} with gi (python3-gi) not found", file=sys.stderr)
        return 1
    store.state_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(_lock_path(), "a") as lock:
        for _ in range(3):
            if _try_lock(lock):
                break
            time.sleep(0.05)  # `running()` holds the lock for an instant
        else:
            return 0
        lock.truncate(0)
        json.dump({"pid": os.getpid(), "start": role.started(os.getpid()),
                   "script": str(SCRIPT), "version": _version()}, lock)
        lock.flush()
        watch = _Watch()
        while True:
            try:
                watch.follow()
            except HerdrError:
                time.sleep(RETRY)


if __name__ == "__main__":
    sys.exit(run())
