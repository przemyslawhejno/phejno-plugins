#!/bin/sh
# End-to-end check with real Claude Code sessions; see README.md. `run.sh [scenario...]`
PYTHONDONTWRITEBYTECODE=1 exec python3 "$(dirname "$(readlink -f "$0")")/e2e.py" "$@"
