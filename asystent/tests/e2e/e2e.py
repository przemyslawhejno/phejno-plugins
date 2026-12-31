"""Runs the scenarios, at most three Claude sessions at once; see README.md."""
from __future__ import annotations

import shutil
import signal
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

from rig import Failed, Rig, note
from scenarios import SCENARIOS

MAX_SESSIONS = 3
# for setting a scenario up and taking it down, on top of its own limit
SPARE_S = 90


class Stopped(BaseException):
    pass


def stop(signum, frame):
    raise Stopped("time limit" if signum == signal.SIGALRM else "interrupted")


def one(name: str, evidence: Path) -> int:
    """One scenario in this process; its verdict is the last line printed."""
    function, _, limit = SCENARIOS[name]
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGALRM, signal.SIGHUP):
        signal.signal(sig, stop)
    started, reason, rig = time.monotonic(), "", None
    signal.alarm(limit)
    try:
        rig = Rig(name)
        rig.up()
        function(rig)
    except (Failed, Stopped) as error:
        reason = str(error)
    except BaseException as error:
        traceback.print_exc()
        reason = f"the script failed: {type(error).__name__}: {error}"
    finally:
        signal.alarm(0)
        # a second Ctrl-C must not leave the server and the notifier behind
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, signal.SIG_IGN)
        if rig:
            try:
                for denied in rig.denials():
                    note(f"stopped by the auto-mode classifier: {denied}")
                refused = rig.denials(final=True)
                if reason and refused:
                    # so that it is not taken for a fault of the plugin
                    reason = (f"denied by the permission check: {refused[0]}; "
                              f"then: {reason.splitlines()[0]}")
                if reason:
                    rig.keep(evidence / name, reason)
            except Exception:
                traceback.print_exc()
            rig.down()
    took = f"({time.monotonic() - started:.0f} s)"
    if reason:
        print(f"FAIL {name} {took} {reason.splitlines()[0]} (evidence: {evidence / name})")
        return 1
    print(f"PASS {name} {took}")
    return 0


def run(names: list[str]) -> int:
    evidence = Path(tempfile.mkdtemp(prefix="asystent-e2e-evidence-", dir="/tmp"))
    logs = evidence / "logs"
    logs.mkdir()
    print(f"logs and evidence: {evidence}", flush=True)
    waiting, running, failed = list(names), {}, []
    try:
        while waiting or running:
            for name in list(waiting):
                busy = sum(SCENARIOS[n][1] for n in running)
                if busy + SCENARIOS[name][1] <= MAX_SESSIONS:
                    waiting.remove(name)
                    with open(logs / f"{name}.log", "w") as log:
                        child = subprocess.Popen(
                            [sys.executable, __file__, "--one", name, str(evidence)],
                            stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
                    running[name] = (child, time.monotonic())
                    print(f"start {name}", flush=True)
            time.sleep(1)
            for name, (child, started) in list(running.items()):
                if child.poll() is None:
                    if time.monotonic() - started > SCENARIOS[name][2] + SPARE_S:
                        child.terminate()
                    continue
                del running[name]
                text = (logs / f"{name}.log").read_text(errors="replace")
                for line in text.splitlines():
                    if line.startswith(("NOTE ", "PASS ", "FAIL ")):
                        print(f"  {name}: {line}" if line.startswith("NOTE ") else line, flush=True)
                if child.returncode:
                    failed.append(name)
                    if "\nFAIL " not in f"\n{text}":
                        print(f"FAIL {name} ended with no verdict (log: {logs / name}.log)")
    except (Stopped, KeyboardInterrupt):
        print("interrupted: ending the running scenarios", flush=True)
        for child, _ in running.values():
            child.terminate()
        for child, _ in running.values():
            child.wait()
        return 130
    if not failed:
        shutil.rmtree(evidence)
    print(f"{len(names) - len(failed)} passed, {len(failed)} failed"
          + (f": {' '.join(failed)}" if failed else ""))
    return 1 if failed else 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["--one"]:
        return one(argv[1], Path(argv[2]))
    if argv[:1] == ["--list"]:
        print("\n".join(SCENARIOS))
        return 0
    unknown = [name for name in argv if name not in SCENARIOS]
    if unknown:
        print(f"error: unknown scenario: {' '.join(unknown)}; one of: {' '.join(SCENARIOS)}",
              file=sys.stderr)
        return 1
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGHUP, stop)
    return run(argv or list(SCENARIOS))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
