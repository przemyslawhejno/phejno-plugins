"""The progress table, the digest that restores the assistant's memory and the machine's state."""
from __future__ import annotations

import os
import unicodedata
from pathlib import Path

import herdr_api
import store

LOADAVG = Path("/proc/loadavg")
MEMINFO = Path("/proc/meminfo")
POWER_SUPPLY = Path("/sys/class/power_supply")
MAX_WORKING = 5
STALE_S = 60 * 60
DIGEST_LIMIT = 6000
TABLE_LIMIT = 3000
EVENT_WIDTH = 200
NO_DATA = "brak danych"
HEADERS = ("Zlecenie", "Sesja", "Etap", "Czeka na", "Ostatni raport")
WIDTHS = (32, 24, 28, 32, 24)
STATE_NAMES = {"draft": "do zatwierdzenia", "approved": "zatwierdzone", "working": "w toku",
               "waiting": "czeka", "done": "gotowe", "failed": "nieudane"}
STATUS_NAMES = {"idle": "bezczynna", "working": "pracuje", "blocked": "zablokowana",
                "done": "skończyła", "unknown": "nieznany"}


def _width(char: str) -> int:
    if unicodedata.category(char) in ("Mn", "Me"):
        return 0
    return 2 if unicodedata.east_asian_width(char) in "WF" else 1


def _printable(text: str, keep: str = "") -> str:
    return "".join(
        c if c in keep or not (unicodedata.category(c)[0] == "C"
                               or unicodedata.category(c) in ("Zl", "Zp"))
        else " " for c in text)


def _line(text: str, width: int) -> str:
    text = " ".join(_printable(text).split())
    if sum(map(_width, text)) <= width:
        return text
    used, kept = 0, ""
    for char in text:
        used += _width(char)
        if used > width - 1:
            break
        kept += char
    return kept + "…"


def _open(reg: dict) -> dict:
    return {aid: a for aid, a in reg["assignments"].items() if a["state"] != "closed"}


def _questions(assignment: dict) -> list[dict]:
    return [q for q in assignment["questions"] if q["answered_at"] is None]


def _others(reg: dict, agents: list[dict]) -> list[dict]:
    """The live agents other than the assistant's own session."""
    own = herdr_api.resolve(reg["assistant"] or {}, agents)
    return [a for a in agents if a is not own]


def _age(report: dict | None, now: float) -> str:
    if not report:
        return "-"
    seconds = max(0, now - report["time"])
    hours, minutes = divmod(int(seconds // 60), 60)
    text = f"{hours} h {minutes} min" if hours else f"{minutes} min"
    return f"{text} (stary)" if seconds > STALE_S else text


def _waits_for(assignment: dict, live: dict | None) -> str:
    questions = _questions(assignment)
    if questions:
        return f"Ciebie ({len(questions)})"
    report = assignment["last_report"]
    if assignment["waits_for"]:
        return assignment["waits_for"]
    if report and report["kind"] == "blocked":
        return report["text"]
    return "okno w sesji" if live and live["agent_status"] == "blocked" else "-"


def _rows(reg: dict, agents: list[dict], now: float) -> list[tuple[str, ...]]:
    others = _others(reg, agents)
    adopted, rows = [], []
    for aid, assignment in _open(reg).items():
        live = herdr_api.resolve(assignment, others)
        adopted.append(live)
        if live:
            session = assignment["agent"] or _name(live)
        elif assignment["session_id"] or assignment["pane_id"]:
            session = "sesja zamknięta"
        else:
            session = "-"
        state = assignment["state"]
        stage = "" if state in ("done", "failed") else assignment["stage"]
        rows.append((f"{aid} {assignment['title']}", session, stage or STATE_NAMES[state],
                     _waits_for(assignment, live), _age(assignment["last_report"], now)))
    for found in others:
        if found not in adopted:
            status = found["agent_status"]
            rows.append(("nieprzejęta", _name(found), STATUS_NAMES.get(status, status),
                         "okno w sesji" if status == "blocked" else "-", "-"))
    return rows


def _name(found: dict) -> str:
    return found.get("name") or found.get("terminal_title_stripped") or found["pane_id"]


def table(reg: dict, agents: list[dict], now: float) -> str:
    rows = [HEADERS] + [tuple(map(_line, row, WIDTHS)) for row in _rows(reg, agents, now)]
    widths = [max(sum(map(_width, cell)) for cell in column) for column in zip(*rows)]
    return "\n".join(
        "  ".join(cell + " " * (width - sum(map(_width, cell)))
                  for cell, width in zip(row, widths)).rstrip()
        for row in rows)


def _verbatim(text: str) -> str:
    """Keeps the words and their line breaks; indented, so they cannot pass for a heading."""
    return "\n    ".join(_printable(text, keep="\n\t").split("\n"))


def _short_table(reg: dict, agents: list[dict], now: float) -> str:
    lines = table(reg, agents, now).split("\n")
    kept = len(lines)
    while len("\n".join(lines[:kept])) > TABLE_LIMIT:
        kept -= 1
    if kept == len(lines):
        return "\n".join(lines)
    return "\n".join(lines[:kept] + [f"{len(lines) - kept} table rows left out: run `asystent table`"])


def _items(reg: dict) -> dict[str, list[str]]:
    """The digest's lists, each oldest first."""
    questions, approvals, notes = [], [], []
    for aid, assignment in _open(reg).items():
        questions += [(q["seq"], f"{aid} question {q['seq']}: {_verbatim(q['text'])}")
                      for q in _questions(assignment)]
        approvals += [(a["date"], f'{aid} {a["date"]}: "{_verbatim(a["words"])}" '
                                  f'(covers: {_verbatim(a["covers"])})')
                      for a in assignment["approvals"]]
        notes += [(n["time"], f"{aid} {n['kind']}: {_verbatim(n['text'])}")
                  for n in assignment["notes"]]
    events = []
    for event in store.unacked():
        source = event["aid"] or f"pane {event['pane']}"
        file = f" (file: {_line(event['file'], EVENT_WIDTH)})" if event["file"] else ""
        events.append(f"#{event['seq']} {source} {event['kind']}: "
                      f"{_line(event['text'], EVENT_WIDTH)}{file}")
    by_age = {name: [text for _, text in sorted(found, key=lambda item: item[0])]
              for name, found in (("questions", questions), ("approvals", approvals),
                                  ("notes", notes))}
    return {**by_age, "events": events}


# in the order they claim room: (key, heading, what to say about the ones left out)
SECTIONS = (
    ("questions", "Open questions", "open questions left out: run `asystent table`"),
    ("approvals", "Approvals, in the owner's words", "approvals left out: run `asystent table`"),
    ("notes", "Decisions and agreed order",
     "oldest notes left out; all are in register.json in the state directory"),
    ("events", "Unacknowledged events",
     "oldest unacknowledged events left out; all are in events.jsonl in the state directory"),
)


def digest(reg: dict, agents: list[dict], now: float) -> str:
    items = _items(reg)
    head = ("Load the `asystent:asystent` skill before acting.\n"
            f"State directory: {store.state_dir()}\n\n"
            f"Progress:\n{_short_table(reg, agents, now)}")
    chosen = {key: set() for key, _, _ in SECTIONS}

    def render() -> str:
        parts = [head]
        for key, heading, omitted in SECTIONS:
            lines = [text for i, text in enumerate(items[key]) if i in chosen[key]]
            left = len(items[key]) - len(lines)
            if left:
                lines.append(f"{left} {omitted}")
            if lines:
                parts.append("\n".join([f"{heading}:", *lines]))
        return "\n\n".join(parts)

    for key, _, _ in SECTIONS:
        for i in reversed(range(len(items[key]))):
            chosen[key].add(i)
            if len(render()) >= DIGEST_LIMIT:
                chosen[key].remove(i)
                # an older report never outlives a newer one; anything else may still fit
                if key == "events":
                    break
    return render()


def _load_line() -> str:
    try:
        load = LOADAVG.read_text(encoding="ascii").split()[0]
    except (OSError, IndexError):
        return NO_DATA
    return f"{load} przy {os.cpu_count()} rdzeniach"


def _free_memory() -> str:
    try:
        for line in MEMINFO.read_text(encoding="ascii").splitlines():
            if line.startswith("MemAvailable:"):
                return f"{int(line.split()[1]) / 1024 ** 2:.1f} GB"
    except (OSError, ValueError, IndexError):
        pass
    return NO_DATA


def _attribute(supply: Path, name: str) -> str:
    try:
        return (supply / name).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _power() -> str:
    supplies = list(POWER_SUPPLY.glob("*"))
    mains = [_attribute(s, "online") for s in supplies if _attribute(s, "type") == "Mains"]
    # a mouse or a headset reports its own battery with scope Device
    batteries = [s for s in supplies if _attribute(s, "type") == "Battery"
                 and _attribute(s, "scope") != "Device"]
    if "1" in mains:
        return "sieć"
    if batteries and (mains or _attribute(batteries[0], "status") == "Discharging"):
        charge = _attribute(batteries[0], "capacity")
        return f"bateria ({charge}%)" if charge else "bateria"
    return "sieć" if batteries else NO_DATA


def _working() -> str:
    try:
        reg = store.load()
        others = _others(reg, herdr_api.agents())
    except herdr_api.HerdrError:
        return NO_DATA
    # a session can report that it works while herdr already shows it idle
    reported = [herdr_api.resolve(a, others) for a in _open(reg).values()
                if a["state"] == "working"]
    count = sum(1 for a in others if a["agent_status"] == "working" or a in reported)
    return f"{count} z {MAX_WORKING}"


def machine() -> str:
    return "\n".join([
        f"Obciążenie: {_load_line()}", f"Wolna pamięć: {_free_memory()}",
        f"Zasilanie: {_power()}", f"Pracujące sesje: {_working()}"])
