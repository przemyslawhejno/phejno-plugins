from __future__ import annotations

import json
import os
import socket
import sys
import tempfile
import threading
from pathlib import Path

SCRIPTS = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts")
)
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)


def composer_screen(typed: str = "") -> str:
    """A composer holding `typed`, wrapped as the terminal wraps it."""
    rule = "─" * 60
    chunks = [typed[i:i + 50] for i in range(0, len(typed), 50)] or [""]
    rows = [f"❯\u00a0{chunks[0]}", *(f"  {chunk}" for chunk in chunks[1:])]
    return "\n".join([rule, *rows, rule, "  ⏵⏵ auto mode on"]) + "\n"


STUB = r'''
import fcntl, json, os, sys
from pathlib import Path

root = Path(__file__).resolve().parent
args = sys.argv[1:]


def finish(result=None, error=None, text=""):
    if error:
        sys.stderr.write(json.dumps({"id": "cli", "error": {"code": error, "message": error}}))
        sys.exit(1)
    sys.stdout.write(text if result is None else json.dumps({"id": "cli", "result": result}))
    sys.exit(0)


with open(root / "lock", "w") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    with open(root / "calls.jsonl", "a", encoding="utf-8") as log:
        log.write(json.dumps(args) + "\n")
    state = json.loads((root / "state.json").read_text(encoding="utf-8"))
    for reply in reversed(state["replies"]):
        if args[: len(reply["prefix"])] == reply["prefix"]:
            finish(reply["result"], reply["error"], reply["text"])
    if args[:2] == ["agent", "list"]:
        finish({"agents": state["agents"]})
    if args[:2] == ["agent", "get"]:
        for agent in state["agents"]:
            if args[2] in (agent.get("pane_id"), agent.get("name")):
                finish({"agent": agent})
        finish(error="agent_not_found")
    if args[:2] == ["pane", "read"]:
        frames = state["screens"].get(args[2])
        if frames is None:
            finish(error="pane_not_found")
        text = frames.pop(0) if len(frames) > 1 else frames[0]
        (root / "state.json").write_text(json.dumps(state), encoding="utf-8")
        finish(text=text)
    finish()
'''


class FakeHerdr:
    """A stub `herdr` binary and event socket in a temporary directory.

    Point the code under test at it with mock.patch.dict(os.environ, fake.env).
    """

    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        binary = self.root / "herdr"
        binary.write_text(f"#!{sys.executable} -S\n{STUB}", encoding="utf-8")
        binary.chmod(0o755)
        self._write({"agents": [], "screens": {}, "replies": []})
        self.socket_path = str(self.root / "herdr.sock")
        self.env = {"HERDR_BIN_PATH": str(binary), "HERDR_SOCKET_PATH": self.socket_path}
        self.subscriptions = []
        self.subscribe_error = None
        self.missing_panes = set()
        self._clients = []
        self._joined = threading.Condition()
        self._server = socket.socket(socket.AF_UNIX)
        self._server.bind(self.socket_path)
        self._server.listen()
        threading.Thread(target=self._serve, daemon=True).start()

    def close(self):
        self.close_events()
        self._server.shutdown(socket.SHUT_RDWR)
        self._server.close()
        self._tmp.cleanup()

    def _read(self):
        return json.loads((self.root / "state.json").read_text(encoding="utf-8"))

    def _write(self, state):
        partial = self.root / "state.tmp"
        partial.write_text(json.dumps(state), encoding="utf-8")
        partial.replace(self.root / "state.json")

    def _set(self, key, value):
        state = self._read()
        state[key] = value
        self._write(state)

    def set_agents(self, agents):
        self._set("agents", agents)

    def set_screen(self, pane_id, *frames):
        """Each read takes the next frame; the last one stays."""
        self._set("screens", {**self._read()["screens"], pane_id: list(frames)})

    def respond(self, *prefix, result=None, error=None, text=""):
        """Answer calls starting with `prefix`; the latest matching answer wins."""
        reply = {"prefix": list(prefix), "result": result, "error": error, "text": text}
        self._set("replies", self._read()["replies"] + [reply])

    def calls(self):
        log = self.root / "calls.jsonl"
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    def _serve(self):
        while True:
            try:
                client, _ = self._server.accept()
            except OSError:
                return
            request = json.loads(client.makefile("rb").readline())
            subscriptions = request["params"]["subscriptions"]
            self.subscriptions.append(subscriptions)
            missing = [s["pane_id"] for s in subscriptions if s.get("pane_id") in self.missing_panes]
            if self.subscribe_error:
                error = {"code": self.subscribe_error}
            elif missing:
                error = {"code": "pane_not_found", "message": f"pane {missing[0]} not found"}
            else:
                error = None
            if error:
                client.sendall(json.dumps({"id": request["id"], "error": error}).encode() + b"\n")
                client.close()
                continue
            reply = {"id": request["id"], "result": {"type": "subscription_started"}}
            with self._joined:
                client.sendall(json.dumps(reply).encode() + b"\n")
                self._clients.append(client)
                self._joined.notify_all()

    def push_event(self, event):
        """Send to every subscriber, waiting for the first one to arrive."""
        self.push_line(json.dumps(event, ensure_ascii=False).encode())

    def push_line(self, line):
        with self._joined:
            if not self._joined.wait_for(lambda: self._clients, timeout=5):
                raise AssertionError("nobody subscribed")
            for client in list(self._clients):
                try:
                    client.sendall(line + b"\n")
                except OSError:
                    client.close()
                    self._clients.remove(client)

    def close_events(self):
        with self._joined:
            for client in self._clients:
                client.close()
            self._clients.clear()
