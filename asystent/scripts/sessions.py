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
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Iterator

import composer
import deliver
import herdr_api
import role
import store
import view
from role import Refused

sleep = time.sleep
clock = time.monotonic
# how long an answered dialog may stay on the screen
GONE_S = 3
NAME = re.compile(r"[a-z][a-z0-9_-]{0,31}")
# above the 30 s herdr itself waits for the session to be ready
START_TIMEOUT_S = 40
# how long a new tab's shell is given to run `claude`
OPEN_CHECKS, OPEN_CHECK_S = 75, 0.2
ELSEWHERE = "the assistant runs in another herdr session"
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


def open_session(aid: str, name: str, workspace_label: str, force: bool = False) -> dict:
    """Starts Claude in a new tab for an approved assignment; the caller flushes the brief."""
    if not NAME.fullmatch(name):
        raise Refused(f"the session name {name!r} does not match {NAME.pattern}")
    # held until the session exists, so two calls cannot take one place or one name
    with _tying():
        reg = store.load()
        assignment = open_assignment(reg, aid)
        if not store.in_force(assignment):
            raise Refused(f"{aid} has no approval from the owner in force")
        if not any(m["kind"] == "brief" and m["state"] == "queued" for m in assignment["messages"]):
            raise Refused(f"{aid} has no brief waiting to be typed")
        project = assignment["project"]
        # herdr would read a relative one from its own folder
        if not os.path.isabs(project) or not os.path.isdir(project):
            raise Refused(f"the project of {aid} is not a directory given in full: {project}")
        agents = herdr_api.agents()
        _refuse_second_session(aid, assignment, agents)
        others = (a for other, a in reg["assignments"].items()
                  if other != aid and a["state"] != "closed")
        if any(found.get("name") == name for found in agents) \
                or any(a["agent"] == name for a in others):
            raise Refused(f"the session name {name} is in use")
        if not force and view.working(agents) >= view.MAX_WORKING:
            raise Refused(f"{view.MAX_WORKING} sessions are already at work; "
                          "another one needs the owner's word (force)")

        tab_id, pane_id = _left_tab(assignment) or _new_tab(workspace_label, name, project)
        old = assignment["session_id"]
        # a delivery under way to the old session would put its message back after the drop
        with deliver.typing_lock(old) if old else nullcontext():
            dropped = store.drop_before_brief(aid)
            # recorded before the start: whatever happens next, the tab is known
            _update(aid, agent=name, pane_id=pane_id, session_id=None,
                    left_tab={"tab_id": tab_id, "pane_id": pane_id})
        try:
            started = herdr_api.call("agent", "start", name, "--kind", "claude",
                                     "--pane", pane_id, timeout=START_TIMEOUT_S)["agent"]
        except herdr_api.HerdrError as exc:
            if exc.code != "agent_not_ready":
                # the next try has nothing left of these to name
                lines = [f"dropped from before the brief: {view.named(aid, dropped)}",
                         *view.reopened(aid, dropped)] if dropped else []
                said = "".join(f"; {line}" for line in lines)
                raise Refused(f"starting the session failed ({exc}); tab {tab_id} "
                              f"(pane {pane_id}) is left and the next try uses it{said}") from None
            status = "blocked"
            _update(aid, left_tab=None)
            store.add_event(aid, "blocked", f"{name} waits at a prompt in its tab: "
                            f"{_prompt_name(pane_id)}. Only the owner can answer it there; "
                            "the brief is typed after that.", pane=pane_id)
        else:
            status = started["agent_status"]
            session_id = herdr_api.session_id(started)
            # without one the delivery reads it; never overwrite what it may have saved
            _update(aid, left_tab=None, **({"session_id": session_id} if session_id else {}))
    label(pane_id, aid, assignment["title"], "start")
    return {"pane_id": pane_id, "status": status, "dropped": dropped}


def adopt(aid: str, target: str) -> None:
    """Ties a running session to an assignment and queues the reporting rules for it."""
    with _tying():
        reg = store.load()
        assignment = open_assignment(reg, aid)
        agents = herdr_api.agents()
        _refuse_second_session(aid, assignment, agents)
        # what is queued would be typed as approved work, ahead of the reporting rules
        if assignment["approvals"] or assignment["messages"]:
            raise Refused(f"{aid} already has an approval or a message; "
                          "adopt into a new assignment")
        found = _free_session(reg, agents, target, aid)
        # the project is where the session works: `rebind` compares it later
        _tie(aid, found, adopted=True, project=_cwd(found) or assignment["project"])
        launcher = shlex.quote(str(role.launcher()))
        store.add_message(aid, "adoption", ADOPTION.format(command=f"{launcher} report {aid}"))
    label(found["pane_id"], aid, assignment["title"], "przejęta")


def rebind(aid: str, target: str) -> None:
    """Follows the same work to the session it goes on in, after `/clear` or a resume."""
    with _tying():
        reg = store.load()
        assignment = open_assignment(reg, aid)
        agents = herdr_api.agents()
        found = _free_session(reg, agents, target, aid)
        old, pane_id, name = assignment["session_id"], assignment["pane_id"], assignment["agent"]
        if not old and (assignment.get("left_tab") or not pane_id):
            raise Refused(f"no session ever ran for {aid}, so there is nothing to rebind")
        current = _live(assignment, agents)
        if current and current is not found:
            raise Refused(f"{aid} still has a session in {current['pane_id']}; "
                          f"{target} does not continue it")
        if not (old and herdr_api.session_id(found) == old or found["pane_id"] == pane_id
                or name and found.get("name") == name):
            raise Refused(f"{target} does not continue {aid}: the session id, the pane "
                          f"({pane_id}) and the name ({name}) all differ")
        cwd = _cwd(found)
        if not inside(cwd, assignment["project"]):
            raise Refused(f"{target} works in {cwd or 'a folder herdr does not show'}, "
                          f"not in the project of {aid} ({assignment['project']})")
        # a delivery to the old session would otherwise write its id back
        with deliver.typing_lock(old or herdr_api.session_id(found)):
            _tie(aid, found)
    finished = assignment["state"] in ("done", "failed")
    stage = (not finished and assignment["stage"]) or view.STATE_NAMES[assignment["state"]]
    label(found["pane_id"], aid, assignment["title"], view.one_line(stage, 40))


def show_dialog(target: str) -> dict:
    """What the session asks; only a `question` can be answered from here."""
    found = _find(target, herdr_api.agents())
    dialog = _screen_dialog(found["pane_id"])
    if dialog is None:
        raise Refused(f"no dialog is open in {target}")
    return {**dialog, "fingerprint": _occurrence(found, dialog)}


def answer_dialog(target: str, fingerprint: str, key: str, owner_words: str) -> None:
    """Presses the owner's chosen option, if the dialog shown to them is still the one open."""
    if not owner_words.strip():
        raise Refused("an answer needs the owner's words")
    open_tab = f"open that tab ({target}) and let the owner answer there"
    session_id = herdr_api.session_id(_find(target, herdr_api.agents()))
    if not session_id:
        raise Refused(f"herdr shows no session id for {target}; {open_tab}")
    with deliver.typing_lock(session_id):
        assignments = store.load()["assignments"]
        found = _find(target, herdr_api.agents())
        # a session nobody adopted is watched only
        aid = next((aid for aid, a in assignments.items()
                    if a["state"] != "closed" and herdr_api.resolve(a, [found])), None)
        if aid is None:
            raise Refused(f"{target} has no open assignment, so nothing is typed into it; "
                          f"{open_tab}")
        if found.get("focused") is not False:
            raise Refused(f"the owner is in that tab ({target}); let them answer there")
        if found.get("state_change_seq") is None:
            raise Refused(f"herdr does not number what {target} shows; {open_tab}")
        pane_id = found["pane_id"]
        dialog = _screen_dialog(pane_id) if found["agent_status"] == "blocked" else None
        if dialog is None:
            raise Refused(f"no dialog is open in {target}")
        if dialog["kind"] != "question":
            raise Refused(f"what {target} shows is not a question with choices; {open_tab}")
        if _occurrence(found, dialog) != fingerprint:
            raise Refused(f"the dialog in {target} has changed; show it to the owner again")
        chosen = next((o["label"] for o in dialog["options"] if o["key"] == key), None)
        if chosen is None:
            raise Refused(f"{key!r} is not an option of the dialog in {target}")
        # first: a key once pressed must never be left without the words behind it
        label_shown = view.one_line(chosen, 80).replace('"', "'")
        store.add_event(aid, "answer", f'owner: "{owner_words}"\nkey {key} in '
                        f'{view.one_line(target, 80)}, labelled "{label_shown}"', pane=pane_id)
        herdr_api.keys(pane_id, key)
        # still locked: a second answer must not read the screen before it is redrawn
        _await_gone(target, pane_id, dialog["fingerprint"])


def bring_owner(target: str) -> None:
    herdr_api.focus(_find(target, herdr_api.agents())["pane_id"])


def bring_assistant() -> None:
    """To the assistant's tab; one is opened only when none is there or on its way."""
    # one press at a time, or two of them open two tabs
    with _tying("assistant.lock"):
        reg = store.load()
        assistant, opened = reg["assistant"], reg.get("opened")
        found = assistant and herdr_api.resolve(assistant, herdr_api.agents())
        if found:
            herdr_api.focus(found["pane_id"])
        elif assistant and role.running(assistant):
            # its tab shows another conversation now; a new one could not take the role
            if assistant["socket"] != herdr_api.socket_path():
                raise Refused(ELSEWHERE)
            herdr_api.focus(assistant["pane_id"])
        elif opened and opened["socket"] == herdr_api.socket_path() \
                and opened["claude_pid"] in _claudes(opened["pane_id"]):
            # by tab: herdr may not have recognised an agent in a pane this new
            herdr_api.call("tab", "focus", opened["tab_id"])
        else:
            _open_assistant()


def _open_assistant() -> None:
    """A new tab in front of the owner; the session in it takes the role itself."""
    try:
        made = herdr_api.call("tab", "create", "--label", "asystent", "--focus")
    except herdr_api.HerdrError as exc:
        if exc.code != "workspace_not_found":
            raise
        made = herdr_api.call("workspace", "create", "--label", "asystent",
                              "--cwd", str(Path.home()), "--focus")
    pane_id = made["root_pane"]["pane_id"]
    herdr_api.call("pane", "run", pane_id, 'claude "/asystent:start"')
    # the shell reads the line only once it has started; until then the tab looks ended
    for _ in range(OPEN_CHECKS):
        claudes = _claudes(pane_id)
        if claudes:
            opened = {"pane_id": pane_id, "tab_id": made["tab"]["tab_id"],
                      "socket": herdr_api.socket_path(), "claude_pid": claudes[0]}
            store.update(lambda reg: reg.update(opened=opened))
            return
        sleep(OPEN_CHECK_S)


def _claudes(pane_id: str) -> list[int]:
    """The process ids of `claude` in the foreground of a pane; none once the pane is gone."""
    try:
        info = herdr_api.call("pane", "process-info", "--pane", pane_id)["process_info"]
    except herdr_api.HerdrError as exc:
        if exc.code != "pane_not_found":
            raise
        return []
    return [p["pid"] for p in info["foreground_processes"] if p["name"] == "claude"]


@contextmanager
def _tying(name: str = "sessions.lock") -> Iterator[None]:
    """One at a time may tie an assignment, or the assistant's tab, to a session."""
    store.state_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(store.state_dir() / name, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def known_assignment(reg: dict, aid: str) -> dict:
    assignment = reg["assignments"].get(aid)
    if assignment is None:
        raise Refused(f"unknown assignment: {aid}")
    return assignment


def open_assignment(reg: dict, aid: str) -> dict:
    assignment = known_assignment(reg, aid)
    if assignment["state"] == "closed":
        raise Refused(f"{aid} is closed")
    return assignment


def _update(aid: str, **fields) -> None:
    store.update(lambda reg: reg["assignments"][aid].update(fields))


def _tie(aid: str, found: dict, **fields) -> None:
    _update(aid, session_id=herdr_api.session_id(found), pane_id=found["pane_id"],
            agent=found.get("name"), left_tab=None, **fields)


def _cwd(found: dict) -> str | None:
    return herdr_api.call("pane", "get", found["pane_id"])["pane"].get("cwd")


def _find(target: str, agents: list[dict]) -> dict:
    for found in agents:
        if target in (found.get("pane_id"), found.get("name")) and found.get("agent") == "claude":
            return found
    raise Refused(f"no Claude session at {target}")


def _live(assignment: dict, agents: list[dict]) -> dict | None:
    """The agent that is the assignment's session, or after `/clear` may be."""
    found = herdr_api.resolve(assignment, agents) \
        or herdr_api.resolve({**assignment, "session_id": None}, agents)
    # an unnamed session is left with its pane only, when its id is listed nowhere
    if found is None and assignment["session_id"]:
        found = next((a for a in agents if a.get("pane_id") == assignment["pane_id"]), None)
    return found


def _refuse_second_session(aid: str, assignment: dict, agents: list[dict]) -> None:
    current = _live(assignment, agents)
    if current:
        raise Refused(f"{aid} already has a session in {current['pane_id']}; "
                      "use rebind if it goes on there")


def inside(path: str | None, folder: str) -> bool:
    if not path or not os.path.isabs(folder):
        return False
    root = os.path.realpath(folder)
    return os.path.commonpath([root, os.path.realpath(path)]) == root


def _free_session(reg: dict, agents: list[dict], target: str, aid: str) -> dict:
    """The target, when it can be identified and is nobody's but perhaps `aid`'s."""
    found = _find(target, agents)
    if not herdr_api.session_id(found):
        raise Refused(f"herdr shows no session id for {target}, so it cannot be told apart")
    assistant = reg["assistant"] or {}
    # by pane too: after its own /clear the register still holds the old session id
    in_its_pane = found["pane_id"] == assistant.get("pane_id")
    if in_its_pane or found is herdr_api.resolve(assistant, agents):
        raise Refused(f"{target} is the assistant's own session")
    for other, assignment in reg["assignments"].items():
        if other != aid and assignment["state"] != "closed" \
                and _live(assignment, agents) is found:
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
    cwd = pane.get("cwd")
    if pane["tab_id"] != left["tab_id"] or pane.get("agent") or not cwd \
            or os.path.realpath(cwd) != os.path.realpath(assignment["project"]):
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


def _screen_dialog(pane_id: str) -> dict | None:
    return composer.parse_dialog(herdr_api.screen(pane_id))


def _occurrence(found: dict, dialog: dict) -> str:
    """This dialog, in this session, at this point of its run: the same words come back."""
    session_id, seq = herdr_api.session_id(found), found.get("state_change_seq")
    seen = f"{session_id}\n{seq}\n{dialog['fingerprint']}"
    return hashlib.sha256(seen.encode("utf-8")).hexdigest()[:12]


def _await_gone(target: str, pane_id: str, shown: str) -> None:
    deadline = clock() + GONE_S
    sent = f"the key was sent to {target}, do not send it again"
    while True:
        sleep(deliver.PAUSE_S)
        try:
            dialog = _screen_dialog(pane_id)
        except herdr_api.HerdrError as exc:
            raise Refused(f"{sent}; its screen could not be read ({exc})") from None
        if not dialog or dialog["fingerprint"] != shown:
            return
        if clock() >= deadline:
            raise Refused(f"{sent}; the dialog is still there, open that tab")


def _prompt_name(pane_id: str) -> str:
    try:
        dialog = _screen_dialog(pane_id)
    except herdr_api.HerdrError:
        dialog = None
    return dialog["header"] if dialog else "one that could not be read"


def label(pane_id: str, aid: str, title: str, stage: str) -> None:
    try:
        herdr_api.label(pane_id, deliver.UNTYPABLE.sub(" ", f"{aid} {title}"), stage)
    except herdr_api.HerdrError:
        pass  # the sidebar is cosmetic and the session is already tied
