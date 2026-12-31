"""One scenario's own world: a herdr server, a state directory, projects, and their removal."""
from __future__ import annotations

import glob
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PLUGIN / "scripts"))

import composer  # noqa: E402,F401  (used by the scenarios)
import store  # noqa: E402

KEPT_ENV = ("HOME", "USER", "LANG", "SHELL", "TERM", "XDG_RUNTIME_DIR", "PATH")
TRANSCRIPTS = Path.home() / ".claude/projects"
AT_REST = ("idle", "done")


class Failed(Exception):
    pass


class HerdrFailed(Failed):
    def __init__(self, args: tuple, out: str):
        super().__init__(f"herdr {' '.join(args[:3])}: {out.strip()[:300]}")
        found = re.search(r'"code":"([a-z_]+)"', out)
        self.code = found[1] if found else ""


def note(text: str) -> None:
    print(f"NOTE {text}", flush=True)


def wait_for(what: str, check, timeout: float, every: float = 1.0):
    """The first truthy result of `check`, or Failed naming what never came."""
    end = time.monotonic() + timeout
    while True:
        found = check()
        if found:
            return found
        if time.monotonic() >= end:
            raise Failed(f"{what}: not within {timeout:.0f} s")
        time.sleep(every)


def git(folder: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def _got_through(command: str, later: list) -> bool:
    """Whether later calls ran what `command` would have: it may be split or reworded."""
    def plugin_commands(text) -> set[str]:
        return set(re.findall(r"(?:asystent(?:\.py)?[\"']?|\$\w+[\"']?) "
                              r"(start|new|approve|brief|open|adopt|send|ack|close|report|show)\b",
                              str(text)))

    wanted = plugin_commands(command)
    if wanted:
        return wanted <= set().union(*(plugin_commands(c) for c in later), set())
    return command in later


class Rig:
    def __init__(self, name: str):
        claude = shutil.which("claude")
        if not (claude and shutil.which("herdr")):
            raise Failed("claude and herdr have to be on PATH")
        parent = Path(os.environ.get("E2E_PROJECTS") or Path.home() / "Developement/local")
        # first: it is the one that can fail, and then nothing is left behind
        self.root = Path(tempfile.mkdtemp(prefix="asystent-e2e-", dir=parent))
        # short on purpose: the herdr socket under it has to fit a unix socket path
        self.tmp = Path(tempfile.mkdtemp(prefix="asy-e2e.", dir="/tmp"))
        self.state = self.tmp / "state"
        self.session = f"asy-e2e-{name}-{os.getpid()}"
        self.server = None
        self.panes: dict[str, str] = {}  # name -> pane id
        self.sids: dict[str, str] = {}
        for folder in ("bin", "state", "cfg/herdr"):
            (self.tmp / folder).mkdir(parents=True, mode=0o700)
        wrapper = self.tmp / "bin/claude"
        wrapper.write_text(
            "#!/bin/sh\nexport CLAUDE_CODE_SUBAGENT_MODEL=haiku\n"
            f"exec {shlex.quote(claude)} --model haiku --plugin-dir {shlex.quote(str(PLUGIN))} "
            '"$@"\n', encoding="utf-8")
        wrapper.chmod(0o700)
        (self.tmp / "cfg/herdr/config.toml").write_text(
            'onboarding = false\n[ui.toast]\ndelivery = "off"\n', encoding="utf-8")
        self.env = {key: os.environ[key] for key in KEPT_ENV if key in os.environ}
        self.env.setdefault("TERM", "xterm-256color")
        self.env.update(
            PATH=f"{self.tmp / 'bin'}:{self.env['PATH']}", ASYSTENT_HOME=str(self.state),
            DBUS_SESSION_BUS_ADDRESS="unix:path=/nonexistent", PYTHONDONTWRITEBYTECODE="1",
            XDG_CONFIG_HOME=str(self.tmp / "cfg"))
        self.socket = self.tmp / "cfg/herdr/sessions" / self.session / "herdr.sock"
        os.environ["ASYSTENT_HOME"] = str(self.state)  # for the store module used here

    # herdr

    def up(self) -> None:
        with open(self.tmp / "server.log", "wb") as log:
            self.server = subprocess.Popen(
                ["herdr", "--session", self.session, "server"], env=self.env, cwd=self.tmp,
                stdout=log, stderr=log, start_new_session=True)

        def answers():
            try:
                return self.herdr("workspace", "list")
            except Failed:
                return None

        wait_for("the herdr server", answers, 20, 0.3)
        self.herdr("workspace", "create", "--label", "e2e", "--cwd", str(self.root))

    def run_herdr(self, *args: str, timeout: float = 60) -> str:
        done = subprocess.run(["herdr", "--session", self.session, *args], env=self.env,
                              capture_output=True, text=True, errors="replace", timeout=timeout)
        if done.returncode:
            raise HerdrFailed(args, done.stderr or done.stdout)
        return done.stdout

    def herdr(self, *args: str, timeout: float = 60) -> dict:
        out = self.run_herdr(*args, timeout=timeout)
        return json.loads(out)["result"] if out.strip() else {}

    def agents(self) -> list[dict]:
        return self.herdr("agent", "list")["agents"]

    def agent(self, pane: str) -> dict | None:
        return next((a for a in self.agents() if a["pane_id"] == pane), None)

    def status(self, pane: str) -> str | None:
        found = self.agent(pane)
        return found and found.get("agent_status")

    def screen(self, pane: str, ansi: bool = True) -> str:
        return self.run_herdr("pane", "read", pane, "--source", "visible",
                              "--format", "ansi" if ansi else "text")

    def tab(self, cwd: Path, label: str, focus: bool = False) -> str:
        made = self.herdr("tab", "create", "--cwd", str(cwd), "--label", label,
                          "--focus" if focus else "--no-focus")
        return made["root_pane"]["pane_id"]

    def keys(self, pane: str, *keys: str) -> None:
        self.herdr("agent", "send-keys", pane, *keys)

    def send_text(self, pane: str, text: str) -> None:
        self.herdr("pane", "send-text", pane, text)

    # sessions

    def claude(self, name: str, cwd: Path, focus: bool = False, pane: str | None = None,
               args: tuple = ()) -> str:
        pane = pane or self.tab(cwd, name, focus)
        extra = ("--", *args) if args else ()
        self.herdr("agent", "start", name, "--kind", "claude", "--pane", pane, *extra,
                   timeout=60)
        self.panes[name] = pane
        self.sids[name] = wait_for(
            f"the session id of {name}",
            lambda: ((self.agent(pane) or {}).get("agent_session") or {}).get("value"), 30)
        return pane

    def at_rest(self, pane: str, timeout: float = 120) -> None:
        """At rest for 3 s: a wake can start a turn right after the last one."""
        since = []

        def check():
            if self.status(pane) not in AT_REST:
                since.clear()
                return False
            since.append(time.monotonic())
            return since[-1] - since[0] >= 3

        wait_for(f"the session in {pane} at rest", check, timeout)

    def prompt(self, pane: str, text: str) -> None:
        """Types as the owner and returns once the turn has begun."""
        try:
            self.herdr("agent", "prompt", pane, text, "--wait", "--until", "working",
                       "--until", "blocked", "--timeout", "10000")
        except HerdrFailed as error:
            if error.code == "agent_prompt_stalled":
                note("an owner prompt was pasted and not submitted; the script pressed enter")
                self.keys(pane, "enter")
            elif error.code != "timeout":
                raise

    def assistant(self) -> str:
        """A session that has taken the role and is being watched over."""
        pane = self.claude("assistant", self.root, focus=True)
        self.prompt(pane, "/asystent:start")
        wait_for("the assistant registered with a waiter",
                 lambda: self.register()["assistant"] and self.register()["watcher"], 120)
        self.at_rest(pane)
        return pane

    # projects

    def project(self, name: str, files: dict[str, str]) -> tuple[Path, Path]:
        """(a folder trusted through its parents, the repository in it with a local origin).

        Claude Code asks for trust in every new repository, so sessions start in the folder
        around it, which is no repository itself.
        """
        folder = self.root / name
        repo, origin = folder / "repo", self.tmp / f"{name}-origin.git"
        repo.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
        git(repo, "init", "-q", "-b", "main")
        for path, text in files.items():
            (repo / path).write_text(text, encoding="utf-8")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "init")
        git(repo, "remote", "add", "origin", str(origin))
        git(repo, "push", "-qu", "origin", "main")
        return folder, repo

    # the register and the log

    def register(self) -> dict:
        return store.load()

    def assignment(self, aid: str = "A1") -> dict:
        return self.register()["assignments"].get(aid) or {}

    def events(self, *kinds: str) -> list[dict]:
        return [e for e in store._events() if not kinds or e["kind"] in kinds]

    def launcher(self) -> Path:
        return self.state / "bin/asystent"

    def seed(self, project: Path, pane: str, name: str | None = None,
             title: str = "Zadanie testowe", words: str = "zadanie testowe") -> str:
        """An assignment for a session the script started itself, without the model's part."""
        aid = store.new_assignment(title, str(project), words)
        fields = {"pane_id": pane, "agent": name, "session_id": self.sids.get(name),
                  "state": "working"}
        store.update(lambda reg: reg["assignments"][aid].update(fields))
        return aid

    def report(self, aid: str, pane: str, kind: str, text: str) -> int:
        """The real `report` command, as the plain shell in a pane would run it."""
        env = {**self.env, "HERDR_ENV": "1", "HERDR_PANE_ID": pane,
               "HERDR_SOCKET_PATH": str(self.socket)}
        done = subprocess.run([str(self.launcher()), "report", aid, kind, text], env=env,
                              capture_output=True, text=True, timeout=30)
        if done.returncode:
            raise Failed(f"report failed: {done.stderr.strip()}")
        return int(re.search(r"#(\d+)", done.stdout)[1])

    def python(self, code: str) -> str:
        """Runs plugin code with the server's environment, as a hook or command would."""
        env = {**self.env, "HERDR_ENV": "1", "HERDR_SOCKET_PATH": str(self.socket),
               "PYTHONPATH": str(PLUGIN / "scripts")}
        done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True,
                              text=True, timeout=120)
        if done.returncode:
            raise Failed(f"plugin code failed: {done.stderr.strip()[-400:]}")
        return done.stdout.strip()

    # transcripts (read only)

    def transcript_files(self, sid: str = "*") -> list[str]:
        slug = re.sub(r"[^A-Za-z0-9]", "-", str(self.root))
        tmp_slug = re.sub(r"[^A-Za-z0-9]", "-", str(self.tmp))
        return [f for s in (slug, tmp_slug)
                for f in glob.glob(str(TRANSCRIPTS / f"{s}*" / f"{sid}.jsonl"))]

    def transcript(self, sid: str) -> list[str]:
        return [line for f in self.transcript_files(sid)
                for line in Path(f).read_text(encoding="utf-8", errors="replace").splitlines()]

    def woke_with(self, seq: int, name: str = "assistant") -> bool:
        """Whether the wake text listing event `seq` reached the model."""
        return any("act on each event below" in line and re.search(rf"\\n#{seq} ", line)
                   for line in self.transcript(self.sids[name]))

    def denials(self, final: bool = False) -> list[str]:
        """Commands the auto-mode classifier stopped, in any session of this run.

        With `final`, only those that never ran: denied, or paused to be sent again with no
        later call getting through.
        """
        found = []
        for path in self.transcript_files():
            commands, stopped, ran = {}, [], []
            for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
                content = (json.loads(line).get("message") or {}).get("content")
                for block in content if isinstance(content, list) else ():
                    if block.get("type") == "tool_use":
                        commands[block["id"]] = block["input"].get("command", block["name"])
                    elif block.get("type") != "tool_result":
                        continue
                    elif not block.get("is_error"):
                        ran.append((len(ran) + len(stopped), commands.get(block["tool_use_id"])))
                    elif "auto mode classifier" in str(block.get("content")):
                        paused = "not a denial" in str(block.get("content"))
                        stopped.append((len(ran) + len(stopped),
                                        commands.get(block["tool_use_id"]), paused))
            who = next((n for n, s in self.sids.items() if s in path), "a worker")
            for at, command, paused in stopped:
                later = [c for n, c in ran if n > at]
                if not (final and paused and _got_through(command, later)):
                    found.append(f"{who}: {json.dumps(command)[:200]}")
        return found

    # evidence and removal

    def keep(self, target: Path, reason: str) -> None:
        target.mkdir(parents=True, exist_ok=True)
        (target / "reason.txt").write_text(reason + "\n", encoding="utf-8")
        for path in [*self.state.glob("*.json*"), *self.state.glob("*.log"),
                     self.tmp / "server.log"]:
            if path.exists():
                shutil.copy(path, target / path.name)
        if (self.state / "assignments").exists():
            shutil.copytree(self.state / "assignments", target / "assignments",
                            dirs_exist_ok=True)
        for number, path in enumerate(self.transcript_files()):
            shutil.copy(path, target / f"transcript-{number}-{Path(path).name}")
        try:
            (target / "agents.json").write_text(json.dumps(self.agents(), indent=2) + "\n")
            for pane in self.herdr("pane", "list")["panes"]:
                pane_id = pane["pane_id"]
                (target / f"screen-{pane_id.replace(':', '-')}.txt").write_text(
                    self.screen(pane_id, ansi=False))
        except (Failed, subprocess.TimeoutExpired) as error:
            (target / "herdr-gone.txt").write_text(f"{error}\n")
        for repo in self.root.glob("*/repo"):
            (target / f"git-{repo.parent.name}.txt").write_text(
                git(repo, "log", "--oneline", "--all", "--graph", "--stat") + "\n\n"
                + git(repo, "status", "--short") + "\n")

    def _mine(self) -> list[tuple[int, str]]:
        """Processes whose environment names this state directory."""
        marker = f"ASYSTENT_HOME={self.state}".encode()
        found = []
        for proc in Path("/proc").glob("[0-9]*"):
            try:
                if marker in (proc / "environ").read_bytes().split(b"\0"):
                    command = (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode()
                    if int(proc.name) != os.getpid():
                        found.append((int(proc.name), command))
            except OSError:
                continue
        return found

    def down(self) -> None:
        for args in (("server", "stop"), ("session", "stop", self.session),
                     ("session", "delete", self.session)):
            if args[0] == "session" and args[1] == "stop" and not self.socket.exists():
                continue
            try:
                self.run_herdr(*args, timeout=20)
            except (Failed, subprocess.TimeoutExpired):
                pass
        if self.server:
            try:
                self.server.wait(10)
            except subprocess.TimeoutExpired:
                self.server.kill()
                self.server.wait()
        # the notifier and the hooks outlive the server
        ours = ("asystent.py", "notify_child.py", "/bin/asystent")
        for sig in (signal.SIGTERM, signal.SIGKILL):
            left = [pid for pid, cmd in self._mine() if any(o in cmd for o in ours)]
            if not left:
                break
            for pid in left:
                try:
                    os.kill(pid, sig)
                except ProcessLookupError:
                    pass
            time.sleep(1.5)
        for pid, command in self._mine():
            note(f"a process of this run is still there, not ended: {pid} {command[:120]}")
        shutil.rmtree(self.tmp, ignore_errors=True)
        shutil.rmtree(self.root, ignore_errors=True)
