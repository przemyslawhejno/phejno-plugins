"""Reads a Claude Code screen as captured with its ANSI colours.

Typing and answering depend on these readings, so whatever is not recognised
is "unknown" for the composer and "other" for a dialog.
"""
from __future__ import annotations

import hashlib
import re

ESCAPE = re.compile(r"\x1b(?:\[([0-9;:?]*)([@-~])|\][^\x07\x1b]*(?:\x07|\x1b\\)|.)")
MARKER = "❯"
# The live composer has a no-break space after the marker; past prompts do not.
PROMPT = MARKER + "\u00a0"
OPTION = re.compile(rf"\s*(?:{MARKER}\s*)?(\d+)\.\s+(.*)")


def classify(ansi: str) -> str:
    content = text(ansi)
    if content is None:
        return "unknown"
    return "draft" if content else "empty"


def text(ansi: str) -> str | None:
    lines = _lines(ansi)
    rows = _composer([plain for plain, _ in lines])
    if rows is None:
        return None
    typed = [lines[i][1] for i in rows]
    if not typed[0].startswith(MARKER):
        return None
    typed[0] = typed[0][len(MARKER):]
    return " ".join(" ".join(typed).split())


def parse_dialog(ansi: str) -> dict | None:
    lines = [plain for plain, _ in _lines(ansi)]
    if not any(lines) or _composer(lines) is not None:
        return None
    rules = _rules(lines)
    block = lines[rules[-1] + 1 if rules else 0:]
    # A screen ending in a rule has no block; it still must not pass for "no dialog".
    if not any(block):
        block = lines
    shown = [line.strip() for line in block if line.strip()]
    unmarked = "\n".join(re.sub(rf"^(\s*){MARKER}", r"\1 ", line) for line in block)
    fingerprint = hashlib.sha256(unmarked.strip("\n").encode("utf-8")).hexdigest()[:12]
    return {**(_question(shown) or _other(shown)), "fingerprint": fingerprint}


def _question(shown: list[str]) -> dict | None:
    if not shown[0].startswith("Ask ·") or "enter to select" not in shown[-1]:
        return None
    wording: list[str] = []
    options: list[dict] = []
    for line in shown[1:-1]:
        option = OPTION.match(line)
        if option:
            options.append({"key": option[1], "label": option[2]})
        elif not options:
            wording.append(line)
    numbered = [o["key"] for o in options] == [str(n) for n in range(1, len(options) + 1)]
    multiple = any(o["label"].startswith(("[", "☐", "☒")) for o in options)
    options = [o for o in options if not o["label"].startswith("Type something")]
    if not numbered or multiple or not options:
        return None
    return {
        "kind": "question",
        "header": shown[0][len("Ask ·"):].strip(),
        "question": " ".join(wording),
        "options": options,
    }


def _other(shown: list[str]) -> dict:
    return {"kind": "other", "header": shown[0], "question": "\n".join(shown[1:]), "options": []}


def _composer(lines: list[str]) -> range | None:
    """Rows between the last two rules, when they are a prompt or shell input."""
    rules = _rules(lines)
    if len(rules) < 2:
        return None
    rows = range(rules[-2] + 1, rules[-1])
    if not rows:
        return None
    first = lines[rows[0]]
    return rows if first == MARKER or first.startswith((PROMPT, "!")) else None


def _rules(lines: list[str]) -> list[int]:
    width = max(map(len, lines), default=0)
    return [i for i, line in enumerate(lines) if line and line == "─" * width]


def _lines(ansi: str) -> list[tuple[str, str]]:
    """Each screen row as (everything shown, the part that is not dim)."""
    rows: list[tuple[str, str]] = []
    dim = False
    for row in ansi.split("\n"):
        shown = solid = ""
        # text, parameters, final byte, text, ...
        parts = ESCAPE.split(row.replace("\r", "")) + [None, None]
        for chunk, parameters, final in zip(parts[::3], parts[1::3], parts[2::3]):
            shown += chunk
            solid += "" if dim else chunk
            if final == "m":
                dim = _dim_after(parameters, dim)
        # rstrip() would also eat the no-break space that marks an empty composer.
        rows.append((shown.rstrip(" "), solid.rstrip(" ")))
    return rows


def _dim_after(parameters: str, dim: bool) -> bool:
    codes = iter(parameters.split(";"))
    for code in codes:
        if code in ("38", "48", "58"):
            # Colour components may be 2, which is not the dim attribute.
            for _ in range({"2": 3, "5": 1}.get(next(codes, ""), 0)):
                next(codes, None)
        elif code == "2":
            dim = True
        elif code in ("", "0", "22"):
            dim = False
    return dim
