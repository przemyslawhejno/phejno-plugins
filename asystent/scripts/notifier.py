"""Clickable desktop notifications about Claude sessions; herdr's own cannot be clicked."""
from __future__ import annotations

import fcntl
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import herdr_api
import store
from herdr_api import Events, HerdrError

BODIES = {"blocked": "Czeka na Ciebie", "done": "Skończyła turę"}
SETTLE = 1.0
RETRY = 15.0
SYSTEM_PYTHON = "/usr/bin/python3"
CHILD = Path(__file__).resolve().parent / "notify_child.py"


def _session(agent: dict) -> str | None:
    return (agent.get("agent_session") or {}).get("value")


def find(agents: list[dict], key: str) -> dict | None:
    """`key` is a session id, or a pane id for a session that had none yet."""
    return (next((a for a in agents if _session(a) == key), None)
            or next((a for a in agents if a["pane_id"] == key), None))


def show(title: str, body: str, session_id: str) -> None:
    child = subprocess.Popen(
        [SYSTEM_PYTHON, str(CHILD), session_id, title, body],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    # Reaps the child in a caller that lives on; it outlives a caller that exits.
    threading.Thread(target=child.wait, daemon=True).start()


class _Watch:
    """What was last seen survives a lost connection, so changes made meanwhile are shown."""

    def __init__(self):
        self.seen: dict[str, str] | None = None  # status by pane id and by session id
        self.pending: dict[str, tuple[str, float]] = {}  # status and when to show it

    def compare(self, agents: list[dict]) -> None:
        seen = {}
        for agent in agents:
            pane, session, status = agent["pane_id"], _session(agent), agent.get("agent_status")
            key = session or pane
            was = status if self.seen is None else self.seen.get(session, self.seen.get(pane))
            if status != was:
                self.pending.pop(key, None)
                if status in BODIES:
                    self.pending[key] = (status, time.monotonic() + SETTLE)
            seen[pane] = status
            if session:
                seen[session] = status
        self.seen = seen

    def show_due(self, agents: list[dict]) -> None:
        for key, (status, due) in list(self.pending.items()):
            found = find(agents, key)
            if not found or found.get("agent_status") != status:
                del self.pending[key]
            elif time.monotonic() >= due:
                del self.pending[key]
                title = found.get("name") or found.get("terminal_title_stripped") \
                    or found.get("terminal_title") or "Claude"
                show(title, BODIES[status], _session(found) or found["pane_id"])

    def follow(self) -> None:
        """Returns when a new pane needs a subscription of its own."""
        subscribed = {a["pane_id"] for a in _claude()}
        events = Events(list(subscribed))
        try:
            while True:
                agents = _claude()
                self.compare(agents)
                self.show_due(agents)
                if {a["pane_id"] for a in agents} - subscribed:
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


def _child_can_run() -> bool:
    try:
        return not subprocess.run([SYSTEM_PYTHON, "-c", "from gi.repository import Gio, GLib"],
                                  capture_output=True, timeout=30).returncode
    except (OSError, subprocess.TimeoutExpired):
        return False


def run() -> int:
    if not _child_can_run():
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
        lock.write(f"{os.getpid()}\n")
        lock.flush()
        watch = _Watch()
        while True:
            try:
                watch.follow()
            except HerdrError:
                time.sleep(RETRY)


if __name__ == "__main__":
    sys.exit(run())
