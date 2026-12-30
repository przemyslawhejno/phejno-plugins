from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import time
from pathlib import Path

PANE_EVENTS = ("created", "agent_detected", "closed", "exited", "moved", "focused")


class HerdrError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code


def _parse(line: str | bytes) -> dict:
    """The JSON object in `line`, or an empty one when there is none."""
    try:
        parsed = json.loads(line)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _from_reply(reply: str) -> HerdrError:
    try:
        error = json.loads(reply)["error"]
        return HerdrError(error["code"], error.get("message", ""))
    except (ValueError, KeyError, TypeError):
        return HerdrError("failed", reply.strip())


def _run(args: tuple[str, ...], timeout: float) -> str:
    binary = os.environ.get("HERDR_BIN_PATH") or "herdr"
    try:
        done = subprocess.run(
            [binary, *args], capture_output=True, encoding="utf-8",
            errors="replace", timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise HerdrError("timeout") from None
    except OSError as exc:
        raise HerdrError("no_herdr", str(exc)) from None
    if done.returncode:
        raise _from_reply(done.stderr or done.stdout)
    return done.stdout


def call(*args: str, timeout: float = 10) -> dict:
    out = _run(args, timeout)
    if not out.strip():
        return {}
    reply = _parse(out)
    if "result" not in reply:
        raise HerdrError("failed", out.strip().splitlines()[0])
    return reply["result"]


def agents() -> list[dict]:
    reply = call("agent", "list")
    if "agents" not in reply:
        raise HerdrError("failed", "no agents in the reply")
    return reply["agents"]


def agent(target: str) -> dict | None:
    try:
        return call("agent", "get", target)["agent"]
    except HerdrError as exc:
        if exc.code == "agent_not_found":
            return None
        raise


def screen(pane_id: str) -> str:
    return _run(("pane", "read", pane_id, "--source", "visible", "--format", "ansi"), 10)


def prompt(target: str, text: str, working: bool) -> str:
    """A working agent queues the text, so there is no state change to wait for."""
    wait = () if working else (
        "--wait", "--until", "working", "--until", "blocked", "--timeout", "8000",
    )
    try:
        call("agent", "prompt", target, text, *wait, timeout=15)
    except HerdrError as exc:
        if exc.code == "agent_prompt_stalled":
            return "stalled"
        if exc.code == "timeout":
            return "unconfirmed"
        raise
    return "started"


def session_id(agent: dict) -> str | None:
    """The Claude session id herdr shows for this agent."""
    return (agent.get("agent_session") or {}).get("value")


def resolve(assignment: dict, agents: list[dict]) -> dict | None:
    """The live agent that is this assignment's session; a pane id alone never proves it."""
    wanted = assignment.get("session_id")
    name = assignment.get("agent")
    for found in agents:
        if wanted:
            if session_id(found) == wanted:
                return found
        elif name and found.get("name") == name and found.get("pane_id") == assignment.get("pane_id"):
            return found
    return None


def keys(target: str, *keys: str) -> None:
    call("agent", "send-keys", target, *keys)


def notify(title: str, body: str) -> None:
    call("notification", "show", title, "--body", body)


def focus(target: str) -> None:
    call("agent", "focus", target)


def label(pane_id: str, task: str | None, stage: str | None) -> None:
    tokens = []
    for name, value in (("task", task), ("stage", stage)):
        tokens += ["--clear-token", name] if value is None else ["--token", f"{name}={value}"]
    call("pane", "report-metadata", pane_id, "--source", "asystent", *tokens)


def socket_path() -> str:
    return os.environ.get("HERDR_SOCKET_PATH") or str(
        Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        / "herdr" / "herdr.sock"
    )


class Events:
    """Subscription on the herdr socket; it is in place once the constructor returns."""

    def __init__(self, pane_ids: list[str]):
        path = socket_path()
        panes = list(dict.fromkeys(pane_ids))
        while True:
            try:
                self._subscribe(path, panes)
                return
            except HerdrError as exc:
                self.close()
                # One closed pane rejects the whole request.
                gone = re.search(r"pane (\S+) not found", str(exc))
                if exc.code != "pane_not_found" or not gone or gone[1] not in panes:
                    raise
                panes.remove(gone[1])

    def _subscribe(self, path: str, pane_ids: list[str]) -> None:
        subscriptions = [
            {"type": "pane.agent_status_changed", "pane_id": pane_id} for pane_id in pane_ids
        ] + [{"type": f"pane.{kind}"} for kind in PANE_EVENTS]
        request = {"id": "s", "method": "events.subscribe",
                   "params": {"subscriptions": subscriptions}}
        self._buffer = b""
        self._socket = socket.socket(socket.AF_UNIX)
        try:
            self._socket.settimeout(10)
            self._socket.connect(path)
            self._socket.sendall(json.dumps(request).encode() + b"\n")
            reply = self._line(time.monotonic() + 10)
        except OSError as exc:
            raise HerdrError("events_closed", str(exc)) from None
        if reply is None:
            raise HerdrError("events_closed", "no answer to the subscription")
        if "result" not in _parse(reply):
            raise _from_reply(reply.decode("utf-8", "replace"))

    def _line(self, deadline: float) -> bytes | None:
        while b"\n" not in self._buffer:
            self._socket.settimeout(max(0.0, deadline - time.monotonic()))
            try:
                chunk = self._socket.recv(65536)
            except (socket.timeout, BlockingIOError):
                return None
            except OSError as exc:
                raise HerdrError("events_closed", str(exc)) from None
            if not chunk:
                raise HerdrError("events_closed")
            self._buffer += chunk
        line, self._buffer = self._buffer.split(b"\n", 1)
        return line

    def next(self, timeout: float) -> dict | None:
        deadline = time.monotonic() + timeout
        while True:
            line = self._line(deadline)
            if line is None:
                return None
            event = _parse(line)
            if isinstance(event.get("event"), str):
                break
        # herdr mixes `pane.agent_status_changed` with `pane_created`, and nests some ids.
        event["event"] = re.sub(r"^pane_", "pane.", event["event"])
        data = event.get("data", {})
        if "pane_id" not in data and "pane" in data:
            data["pane_id"] = data["pane"]["pane_id"]
        return event

    def close(self) -> None:
        self._socket.close()
