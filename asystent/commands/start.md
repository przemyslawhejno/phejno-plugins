---
description: Make this session the assistant that delegates to other sessions, or resume it
---

1. Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/asystent.py" start`. On `error:` tell the owner what it says; when another session is the assistant, this one stays read-only.
2. Load the `asystent:asystent` skill and follow it.
3. Report to the owner in their language: where the work stands, what waits for them (the first question, with your recommendation), and the sessions not adopted, asking which to adopt. Include any warning `start` printed.
