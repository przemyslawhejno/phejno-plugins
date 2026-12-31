from __future__ import annotations

import io
import json
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

PLUGIN = Path(__file__).resolve().parent.parent
SCRIPTS = str(PLUGIN / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import herdr_api  # noqa: E402
import store  # noqa: E402

RULE = "─" * 60


def composer_screen(typed: str = "") -> str:
    """A composer holding `typed`, wrapped as the terminal wraps it."""
    chunks = [typed[i:i + 50] for i in range(0, len(typed), 50)] or [""]
    rows = [f"❯\u00a0{chunks[0]}", *(f"  {chunk}" for chunk in chunks[1:])]
    return "\n".join([RULE, *rows, RULE, "  ⏵⏵ auto mode on"]) + "\n"


def agent(pane_id="w1:p1", session="s1", status="idle", **fields) -> dict:
    """A Claude as `herdr agent list` shows it; a field given as None is left out."""
    found = {"agent": "claude", "pane_id": pane_id, "agent_status": status, **fields}
    if session:
        found["agent_session"] = {"value": session}
    return {key: value for key, value in found.items() if value is not None}


class Case(unittest.TestCase):
    def patch(self, patcher):
        patcher.start()
        self.addCleanup(patcher.stop)

    def temp_dir(self) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Path(tmp.name)

    def assignment(self, aid="A1") -> dict:
        return store.load()["assignments"][aid]


class HerdrCase(Case):
    """With a fake herdr in `self.herdr`; the code under test still has to be pointed at it."""

    def setUp(self):
        self.herdr = FakeHerdr()
        self.addCleanup(self.herdr.close)

    def calls(self, *prefix) -> list:
        return [c for c in self.herdr.calls() if c[:len(prefix)] == list(prefix)]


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
    state = json.loads((root / "state.json").read_text(encoding="utf-8"))
    # after the read: a test that sees the call logged may change the state for the next one
    with open(root / "calls.jsonl", "a", encoding="utf-8") as log:
        log.write(json.dumps(args) + "\n")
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
    if args[:2] == ["workspace", "list"]:
        finish({"workspaces": state.get("workspaces", [])})
    if args[:2] in (["workspace", "create"], ["tab", "create"]):
        n = state["made"] = state.get("made", 0) + 1
        cwd = args[args.index("--cwd") + 1] if "--cwd" in args else "/"
        pane = {"pane_id": f"w9:p{n}", "tab_id": f"w9:t{n}", "cwd": cwd}
        state.setdefault("panes", {})[pane["pane_id"]] = pane
        (root / "state.json").write_text(json.dumps(state), encoding="utf-8")
        finish({"tab": {"tab_id": pane["tab_id"]}, "root_pane": pane})
    if args[:2] == ["pane", "get"]:
        pane = state.get("panes", {}).get(args[2])
        if pane is None:
            finish(error="pane_not_found")
        for agent in state["agents"]:
            if agent.get("pane_id") == args[2]:
                pane = {**pane, "agent": agent.get("agent")}
        finish({"pane": pane})
    if args[:2] == ["agent", "start"]:
        agent = {"agent": args[args.index("--kind") + 1], "name": args[2],
                 "pane_id": args[args.index("--pane") + 1], "agent_status": "idle",
                 "focused": False, "agent_session": {"value": f"session-{args[2]}"}}
        state["agents"].append(agent)
        (root / "state.json").write_text(json.dumps(state), encoding="utf-8")
        finish({"agent": agent})
    if args[:2] == ["pane", "read"]:
        frames = state["screens"].get(args[2])
        if frames is None:
            finish(error="pane_not_found")
        text = frames.pop(0) if len(frames) > 1 else frames[0]
        (root / "state.json").write_text(json.dumps(state), encoding="utf-8")
        finish(text=text)
    finish()
'''


_STUB_CODE = compile(STUB, "herdr", "exec")
_IN_PROCESS = threading.Lock()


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
        self.reset()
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

    def reset(self):
        """No agents, screens, panes or canned answers; the call log stays."""
        self._write({"agents": [], "screens": {}, "replies": []})

    def run(self, command, **_):
        """`subprocess.run` for the stub without the process: the same script, in here."""
        out, err, code = io.StringIO(), io.StringIO(), 0
        with _IN_PROCESS, mock.patch.object(sys, "argv", command), \
                redirect_stdout(out), redirect_stderr(err):
            try:
                exec(_STUB_CODE, {"__file__": command[0]})
            except SystemExit as stop:
                code = stop.code
        return subprocess.CompletedProcess(command, code, out.getvalue(), err.getvalue())

    def in_process(self):
        """A patcher that answers herdr calls in here, sparing a process for each."""
        return mock.patch.object(herdr_api, "subprocess", mock.Mock(
            run=self.run, TimeoutExpired=subprocess.TimeoutExpired))

    def set_agents(self, agents):
        self._set("agents", agents)

    def set_workspaces(self, workspaces):
        self._set("workspaces", workspaces)

    def set_pane(self, pane_id, **fields):
        """Change what `pane get` shows, or add a pane; None drops a field, no fields the pane."""
        panes = self._read().get("panes", {})
        if fields:
            pane = {**panes.get(pane_id, {"pane_id": pane_id}), **fields}
            panes[pane_id] = {k: v for k, v in pane.items() if v is not None}
        else:
            del panes[pane_id]
        self._set("panes", panes)

    def reset_panes(self):
        self._set("panes", {})

    def set_screen(self, pane_id, *frames):
        """Each read takes the next frame; the last one stays."""
        self._set("screens", {**self._read()["screens"], pane_id: list(frames)})

    def respond(self, *prefix, result=None, error=None, text=""):
        """Answer calls starting with `prefix`; the latest matching answer wins."""
        reply = {"prefix": list(prefix), "result": result, "error": error, "text": text}
        self._set("replies", self._read()["replies"] + [reply])

    def forget_replies(self):
        self._set("replies", [])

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
            line = client.makefile("rb").readline()
            if not line:
                client.close()  # connected only to see whether a server is there
                continue
            request = json.loads(line)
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
