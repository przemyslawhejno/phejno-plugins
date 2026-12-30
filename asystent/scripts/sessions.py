"""Opens, adopts and re-ties worker sessions, and answers their question dialogs.

A target is a pane id or a session name. Whatever cannot be told apart for
certain is refused; `herdr_api.HerdrError` passes through.
"""
from __future__ import annotations

import fcntl
import hashlib
import os
import re
import shlex
from contextlib import contextmanager
from typing import Iterator

import composer
import deliver
import herdr_api
import store
import view

NAME = re.compile(r"[a-z][a-z0-9_-]{0,31}")
# above the 30 s herdr itself waits for the session to be ready
START_TIMEOUT_S = 40
ADOPTION = """# Reporting to the assistant

An assistant (another Claude session, not the owner) now coordinates the owner's sessions.
This message approves nothing: your current work and permissions stay as they are.

Report with this command, on phase changes only:

    {command} <kind> "<text>"

Kinds: received, progress, question, blocked, paused (say what you wait for), done, failed.
`--file <path>` attaches a report file.

Now:

1. `{command} received "<one line>" --message <n>`, where `<n>` is the number after the
   slash in the line that sent you here.
2. `{command} progress "<your goal and the stage it is at>"`

- Send a question for the owner as a `question` report with options and your recommendation,
  not as a dialog, and go on with work that does not depend on the answer.
- `done` needs evidence: a commit, a tag or a file.
- What the owner types in this session wins; report the change.
"""


class Refused(Exception):
    pass


def open_session(aid: str, name: str, workspace_label: str, force: bool = False) -> dict:
    """Starts Claude in a new tab for an approved assignment; the caller flushes the brief."""
    if not NAME.fullmatch(name):
        raise Refused(f"the session name {name!r} does not match {NAME.pattern}")
    # held until the session exists, so two calls cannot take one place or one name
    with _tying():
        reg = store.load()
        assignment = _assignment(reg, aid)
        if not assignment["approvals"]:
            raise Refused(f"{aid} has no approval from the owner")
        if not any(m["kind"] == "brief" and m["state"] == "queued" for m in assignment["messages"]):
            raise Refused(f"{aid} has no brief waiting to be typed")
        project = assignment["project"]
        if not os.path.isdir(project):
            raise Refused(f"the project of {aid} is not a directory: {project}")
        agents = herdr_api.agents()
        if herdr_api.resolve(assignment, agents):
            raise Refused(f"{aid} already has a session")
        others = (a for other, a in reg["assignments"].items()
                  if other != aid and a["state"] != "closed")
        if any(found.get("name") == name for found in agents) \
                or any(a["agent"] == name for a in others):
            raise Refused(f"the session name {name} is in use")
        if not force and view.working(agents) >= view.MAX_WORKING:
            raise Refused(f"{view.MAX_WORKING} sessions are already at work; "
                          "another one needs the owner's word (force)")

        tab_id, pane_id = _left_tab(assignment) or _new_tab(workspace_label, name, project)
        # recorded before the start: whatever happens next, the tab is known
        _update(aid, agent=name, pane_id=pane_id, session_id=None,
                left_tab={"tab_id": tab_id, "pane_id": pane_id})
        try:
            started = herdr_api.call("agent", "start", name, "--kind", "claude",
                                     "--pane", pane_id, timeout=START_TIMEOUT_S)["agent"]
        except herdr_api.HerdrError as exc:
            if exc.code != "agent_not_ready":
                raise Refused(f"starting the session failed ({exc}); tab {tab_id} "
                              f"(pane {pane_id}) is left and the next try uses it") from None
            status = "blocked"
            _update(aid, left_tab=None)
            store.add_event(aid, "blocked", f"{name} waits at a prompt in its tab: "
                            f"{_prompt_name(pane_id)}. Only the owner can answer it there; "
                            "the brief is typed after that.", pane=pane_id)
        else:
            status = started["agent_status"]
            session_id = _session_id(started)
            # without one the delivery reads it; never overwrite what it may have saved
            _update(aid, left_tab=None, **({"session_id": session_id} if session_id else {}))
    _label(pane_id, aid, assignment["title"], "start")
    return {"pane_id": pane_id, "status": status}


def adopt(aid: str, target: str) -> None:
    """Ties a running session to an assignment and queues the reporting rules for it."""
    with _tying():
        reg = store.load()
        assignment = _assignment(reg, aid)
        agents = herdr_api.agents()
        if herdr_api.resolve(assignment, agents):
            raise Refused(f"{aid} already has a session; use rebind to move it")
        found = _free_session(reg, agents, target, aid)
        _tie(aid, found, adopted=True)
        launcher = shlex.quote(str(store.state_dir().absolute() / "bin" / "asystent"))
        store.add_message(aid, "adoption", ADOPTION.format(command=f"{launcher} report {aid}"))
    _label(found["pane_id"], aid, assignment["title"], "przejęta")


def rebind(aid: str, target: str) -> None:
    """Ties the assignment to the session it continues in, after `/clear` or a resume."""
    with _tying():
        reg = store.load()
        assignment = _assignment(reg, aid)
        agents = herdr_api.agents()
        found = _free_session(reg, agents, target, aid)
        old = assignment["session_id"] or _session_id(herdr_api.resolve(assignment, agents) or {})
        # a delivery to the old session would otherwise write its id back
        with deliver.typing_lock(old or _session_id(found)):
            _tie(aid, found)


def show_dialog(target: str) -> dict:
    """What the session asks; only a `question` can be answered from here."""
    found = _find(target, herdr_api.agents())
    dialog = _dialog(found)
    if dialog is None:
        raise Refused(f"no dialog is open in {target}")
    return dialog


def answer_dialog(target: str, fingerprint: str, key: str) -> None:
    """Presses the owner's chosen option, if the dialog shown to them is still the one open."""
    open_tab = f"open that tab ({target}) and let the owner answer there"
    session_id = _session_id(_find(target, herdr_api.agents()))
    if not session_id:
        raise Refused(f"herdr shows no session id for {target}; {open_tab}")
    with deliver.typing_lock(session_id):
        assignments = store.load()["assignments"].values()
        found = _find(target, herdr_api.agents())
        # a session nobody adopted is watched only
        if not any(a["state"] != "closed" and herdr_api.resolve(a, [found]) for a in assignments):
            raise Refused(f"{target} has no open assignment, so nothing is typed into it; "
                          f"{open_tab}")
        dialog = _dialog(found) if found["agent_status"] == "blocked" else None
        if dialog is None:
            raise Refused(f"no dialog is open in {target}")
        if dialog["kind"] != "question":
            raise Refused(f"what {target} shows is not a question with choices; {open_tab}")
        if dialog["fingerprint"] != fingerprint:
            raise Refused(f"the dialog in {target} has changed; show it to the owner again")
        if key not in (option["key"] for option in dialog["options"]):
            raise Refused(f"{key!r} is not an option of the dialog in {target}")
        herdr_api.keys(found["pane_id"], key)


def bring_owner(target: str) -> None:
    herdr_api.focus(_find(target, herdr_api.agents())["pane_id"])


@contextmanager
def _tying() -> Iterator[None]:
    """One at a time may tie an assignment to a session."""
    store.state_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(store.state_dir() / "sessions.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _assignment(reg: dict, aid: str) -> dict:
    assignment = reg["assignments"].get(aid)
    if assignment is None:
        raise Refused(f"unknown assignment: {aid}")
    if assignment["state"] == "closed":
        raise Refused(f"{aid} is closed")
    return assignment


def _update(aid: str, **fields) -> None:
    store.update(lambda reg: reg["assignments"][aid].update(fields))


def _tie(aid: str, found: dict, **fields) -> None:
    _update(aid, session_id=_session_id(found), pane_id=found["pane_id"],
            agent=found.get("name"), left_tab=None, **fields)


def _session_id(found: dict) -> str | None:
    return (found.get("agent_session") or {}).get("value")


def _find(target: str, agents: list[dict]) -> dict:
    for found in agents:
        if target in (found.get("pane_id"), found.get("name")) and found.get("agent") == "claude":
            return found
    raise Refused(f"no Claude session at {target}")


def _free_session(reg: dict, agents: list[dict], target: str, aid: str) -> dict:
    """The target, when it can be identified and is nobody's but perhaps `aid`'s."""
    found = _find(target, agents)
    if not _session_id(found):
        raise Refused(f"herdr shows no session id for {target}, so it cannot be told apart")
    if found is herdr_api.resolve(reg["assistant"] or {}, agents):
        raise Refused(f"{target} is the assistant's own session")
    for other, assignment in reg["assignments"].items():
        if other == aid or assignment["state"] == "closed":
            continue
        # by name and pane too: after /clear the worker has a new session id
        if herdr_api.resolve(assignment, [found]) \
                or herdr_api.resolve({**assignment, "session_id": None}, [found]):
            raise Refused(f"{target} already belongs to {other}; close it or rebind it")
    return found


def _left_tab(assignment: dict) -> tuple[str, str] | None:
    """The tab a failed start left, if its pane is still there, empty and in the project."""
    left = assignment.get("left_tab")
    if not left:
        return None
    try:
        pane = herdr_api.call("pane", "get", left["pane_id"])["pane"]
    except herdr_api.HerdrError as exc:
        if exc.code != "pane_not_found":
            raise
        return None
    project = assignment["project"]
    if pane["tab_id"] != left["tab_id"] or pane.get("agent") \
            or os.path.realpath(pane.get("cwd") or project) != os.path.realpath(project):
        return None
    return left["tab_id"], left["pane_id"]


def _new_tab(workspace_label: str, name: str, project: str) -> tuple[str, str]:
    workspaces = herdr_api.call("workspace", "list")["workspaces"]
    workspace = next((w for w in workspaces if w.get("label") == workspace_label), None)
    place = ("--cwd", project)
    if workspace:
        made = herdr_api.call("tab", "create", "--workspace", workspace["workspace_id"], *place,
                              "--label", name, "--no-focus")
    else:
        # a new workspace comes with its first tab
        made = herdr_api.call("workspace", "create", "--label", workspace_label, *place,
                              "--no-focus")
    return made["tab"]["tab_id"], made["root_pane"]["pane_id"]


def _dialog(found: dict) -> dict | None:
    dialog = composer.parse_dialog(herdr_api.screen(found["pane_id"]))
    if dialog:
        # two sessions can ask the very same thing
        seen = f"{_session_id(found)}\n{dialog['fingerprint']}".encode("utf-8")
        dialog["fingerprint"] = hashlib.sha256(seen).hexdigest()[:12]
    return dialog


def _prompt_name(pane_id: str) -> str:
    try:
        dialog = composer.parse_dialog(herdr_api.screen(pane_id))
    except herdr_api.HerdrError:
        dialog = None
    return dialog["header"] if dialog else "one that could not be read"


def _label(pane_id: str, aid: str, title: str, stage: str) -> None:
    try:
        herdr_api.label(pane_id, f"{aid} {title}", stage)
    except herdr_api.HerdrError:
        pass  # the sidebar is cosmetic and the session is already tied
