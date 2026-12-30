"""Clickable desktop notifications about Claude sessions; herdr's own cannot be clicked."""
from __future__ import annotations

import fcntl
import html
import os
import re
import shutil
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
SAFE_TOKEN = re.compile(r"[\w./:+=@ -]+", re.ASCII)
TERMINAL = "org.gnome.Ptyxis"


def _session(agent: dict) -> str | None:
    return (agent.get("agent_session") or {}).get("value")


def _find(agents: list[dict], key: str) -> dict | None:
    """`key` is a session id, or a pane id for a session that had none yet."""
    return (next((a for a in agents if _session(a) == key), None)
            or next((a for a in agents if a["pane_id"] == key), None))


def show(title: str, body: str, session_id: str) -> None:
    child = subprocess.Popen(
        [sys.executable, os.path.abspath(__file__), "--wait", session_id, title, body],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    # Reaps the child in a caller that lives on; it outlives a caller that exits.
    threading.Thread(target=child.wait, daemon=True).start()


def _wait_for_click(session_id: str, title: str, body: str) -> None:
    # notify-send expands backslash escapes in the body, and the shell reads it as markup.
    body = html.escape(body, quote=False).replace("\\", "\\\\")
    read, write = os.pipe()
    with os.fdopen(read, encoding="utf-8", errors="replace") as token:
        try:
            done = subprocess.run(
                ["notify-send", "--app-name", "Herdr", "--action", "default=Otwórz",
                 "--activation-token-fd", str(write), "--", title, body],
                stdout=subprocess.PIPE, pass_fds=[write],
            )
        finally:
            os.close(write)
        if done.stdout.strip() == b"default":
            on_click(session_id, token.read().strip())


def on_click(session_id: str, token: str) -> None:
    found = _find(herdr_api.agents(), session_id)
    if found:
        herdr_api.focus(found["pane_id"])
        _raise_terminal(token)


def _gdbus(name: str, path: str, method: str, argument: str) -> str:
    try:
        return subprocess.run(
            ["gdbus", "call", "--session", "--dest", name, "--object-path", path,
             "--method", method, argument],
            capture_output=True, encoding="utf-8", errors="replace", timeout=10,
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _raise_terminal(token: str) -> None:
    # Activating a name nobody owns would start a new, empty terminal.
    owned = _gdbus("org.freedesktop.DBus", "/org/freedesktop/DBus",
                   "org.freedesktop.DBus.NameHasOwner", TERMINAL)
    if "true" not in owned:
        return
    data = f"{{'activation-token': <'{token}'>}}" if SAFE_TOKEN.fullmatch(token) else "{}"
    _gdbus(TERMINAL, "/org/gnome/Ptyxis", "org.freedesktop.Application.Activate", data)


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
            found = _find(agents, key)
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


def run() -> int:
    if not shutil.which("notify-send"):
        print("error: notify-send not found", file=sys.stderr)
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
    if sys.argv[1:2] == ["--wait"]:
        _wait_for_click(*sys.argv[2:])
    else:
        sys.exit(run())
