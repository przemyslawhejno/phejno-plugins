#!/usr/bin/env python3
"""Overall percent to release and an expected finish of the tasks, from task counts and the pace so far."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import sys

# Back-test on finished initiatives (2026-12): real time was typically 1.5x the pace-based one, 2.3x in the last quarter.
SLOW = 2.5
MIN_DONE = 3


def moment(text: str) -> dt.datetime:
    when = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    return when if when.tzinfo else when.astimezone()


def progress(done: int, total: int, closing_done: int, closing_total: int,
             start: dt.datetime | None, now: dt.datetime) -> dict:
    if total < 1 or not 0 <= done <= total or not 0 <= closing_done <= closing_total:
        raise ValueError("counts must satisfy 0 <= done <= total, total >= 1")
    units, all_units = done + closing_done, total + closing_total
    out = {"tasks": f"{done}/{total}", "closing": f"{closing_done}/{closing_total}",
           "pct_to_release": 100 * units // all_units, "tasks_finish": None}
    if done == total:
        out["note"] = "tasks done; estimate the closing steps from measured runs"
    elif start is None or done < MIN_DONE:
        out["note"] = f"no estimate: needs --start and at least {MIN_DONE} tasks done"
    else:
        if start >= now:
            raise ValueError("--start must be before now")
        left = (now - start) / done * (total - done)
        out["tasks_finish"] = {"from": (now + left).isoformat(timespec="minutes"),
                               "to": (now + left * SLOW).isoformat(timespec="minutes"),
                               "hours": [round(left.total_seconds() / 3600, 1),
                                         round(left.total_seconds() * SLOW / 3600, 1)]}
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--done", type=int, help="tasks really done (merged); default: the ledger's count")
    ap.add_argument("--total", type=int, help="all tasks; default: the ledger's count")
    ap.add_argument("--ledger", help="tech-lead ledger.json, to fill or cross-check the counts")
    ap.add_argument("--closing-done", type=int, default=0, help="closing steps done")
    ap.add_argument("--closing-total", type=int, default=4, help="default 4: full tests, final review, merge, release")
    ap.add_argument("--start", help="ISO time the work began")
    ap.add_argument("--now", help="ISO time to count from; default: the clock")
    a = ap.parse_args(argv)
    try:
        done, total, mismatch = a.done, a.total, None
        if a.ledger:
            data = json.loads(pathlib.Path(a.ledger).read_text(encoding="utf-8"))
            counted = (len(data.get("done", [])), len(data["tasks"]))
            done, total = counted[0] if done is None else done, counted[1] if total is None else total
            if (done, total) != counted:
                mismatch = f"ledger says {counted[0]}/{counted[1]}, reported {done}/{total}"
        if done is None or total is None:
            raise ValueError("give --done and --total, or --ledger")
        now = moment(a.now) if a.now else dt.datetime.now().astimezone()
        out = progress(done, total, a.closing_done, a.closing_total, moment(a.start) if a.start else None, now)
        if mismatch:
            out["mismatch"] = mismatch
        print(json.dumps(out, ensure_ascii=False, indent=2))
    except (ValueError, KeyError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
