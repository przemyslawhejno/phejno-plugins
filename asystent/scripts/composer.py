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
# compared whole: a prompt of another kind may use the same words
QUESTION_FOOTER = "↑/↓ to navigate · enter to select · esc to cancel"


def classify(ansi: str) -> str:
    content = text(ansi)
    if content is None:
        return "unknown"
    return "draft" if content else "empty"


def text(ansi: str) -> str | None:
    lines = _lines(ansi)
    rows = _composer([plain for plain, _, _ in lines])
    if rows is None:
        return None
    typed = [lines[i][1] for i in rows]
    if not typed[0].startswith(MARKER):
        return None
    typed[0] = typed[0][len(MARKER):]
    return " ".join(" ".join(typed).split())


def parse_dialog(ansi: str) -> dict | None:
    rows = _lines(ansi)
    lines = [plain for plain, _, _ in rows]
    if not any(lines) or _composer(lines) is not None:
        return None
    rules = _rules(lines)
    start = rules[-1] + 1 if rules else 0
    # A screen ending in a rule has no block; it still must not pass for "no dialog".
    if not any(lines[start:]):
        start = 0
    block = lines[start:]
    shown = [line.strip() for line in block if line.strip()]
    styled = [(plain, styles) for plain, _, styles in rows[start:] if plain.strip()]
    unmarked = "\n".join(re.sub(rf"^(\s*){MARKER}", r"\1 ", line) for line in block)
    fingerprint = hashlib.sha256(unmarked.strip("\n").encode("utf-8")).hexdigest()[:12]
    return {**(_question(styled) or _other(shown)), "fingerprint": fingerprint}


def _question(rows: list[tuple[str, list]]) -> dict | None:
    shown = [line.strip() for line, _ in rows]
    if not shown[0].startswith("Ask ·") or shown[-1] != QUESTION_FOOTER:
        return None
    wording: list[str] = []
    options: list[dict] = []
    for line, styles in rows[1:-1]:
        option = OPTION.match(line)
        if option:
            options.append({"key": option[1], "label": option[2], "description": ""})
            column = option.start(2)
            number, label = styles[option.start(1)], styles[column]
        elif not options:
            wording.append(line.strip())
        else:
            # Under an option a wrapped label and a description share the column;
            # only the colour tells them apart, the description having the number's.
            indent = len(line) - len(line.lstrip())
            if indent != column or number == label:
                return None
            last = options[-1]
            if styles[indent] == number:
                last["description"] = f"{last['description']} {line.strip()}".lstrip()
            elif styles[indent] == label and not last["description"]:
                last["label"] += f" {line.strip()}"
            else:
                return None
    numbered = [o["key"] for o in options] == [str(n) for n in range(1, len(options) + 1)]
    multiple = any(o["label"].startswith(("[", "☐", "☒")) for o in options)
    free_text = [o for o in options if o["label"].startswith("Type something")]
    options = [o for o in options if o not in free_text]
    # what stands under the free-text row would be shown to nobody
    hidden = any(o["description"] for o in free_text)
    if not numbered or multiple or hidden or not options:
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


def _lines(ansi: str) -> list[tuple[str, str, list[tuple[str, bool]]]]:
    """Each screen row: all shown, the part not dim, and the (colour, dim) of each character."""
    rows = []
    colour, dim = "", False
    for row in ansi.split("\n"):
        shown = solid = ""
        styles: list[tuple[str, bool]] = []
        # text, parameters, final byte, text, ...
        parts = ESCAPE.split(row.replace("\r", "")) + [None, None]
        for chunk, parameters, final in zip(parts[::3], parts[1::3], parts[2::3]):
            shown += chunk
            solid += "" if dim else chunk
            styles += [(colour, dim)] * len(chunk)
            if final == "m":
                colour, dim = _style_after(parameters, colour, dim)
        # rstrip() would also eat the no-break space that marks an empty composer.
        rows.append((shown.rstrip(" "), solid.rstrip(" "), styles))
    return rows


def _style_after(parameters: str, colour: str, dim: bool) -> tuple[str, bool]:
    codes = iter(parameters.split(";"))
    for code in codes:
        if code in ("38", "48", "58"):
            # Colour components may be 2, which is not the dim attribute.
            kind = next(codes, "")
            values = [next(codes, "") for _ in range({"2": 3, "5": 1}.get(kind, 0))]
            if code == "38":
                colour = ";".join([kind, *values])
        elif code == "2":
            dim = True
        elif code == "22":
            dim = False
        elif code in ("", "0"):
            colour, dim = "", False
        elif code == "39":
            colour = ""
        elif code.isdigit() and (30 <= int(code) <= 37 or 90 <= int(code) <= 97):
            colour = code
    return colour, dim
