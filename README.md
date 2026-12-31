# phejno-plugins

Personal Claude Code plugin marketplace.

## Installation

```bash
claude plugins marketplace add przemyslawhejno/phejno-plugins
```

## Available Plugins

### claude-codemap

Generates and maintains a codemap in `.claude/codemap/` for fast file lookup and symbol navigation, reducing token usage and speeding up navigation.

```bash
claude plugins install claude-codemap@phejno-plugins
```

### statusline

Custom status line: model/effort, context usage, prompt cache hit rate, 5h/7d rate-limit usage, session/daily/monthly cost tracking, git branch, and cwd.

```bash
claude plugins install statusline@phejno-plugins
```

After installing, run `/statusline:setup-statusline` to wire it into `~/.claude/settings.json`, then restart Claude Code. Requires `jq` and `git` on PATH.

### model-manager

Per-task model and effort policy for subagents: Opus coordinates, Sonnet implements, Haiku does mechanical work. Enforces explicit dispatch choices, routes named agents such as reviewers and Explore, and reports cost by model.

```bash
claude plugins install model-manager@phejno-plugins
```

### tech-lead

Lead orchestrator: plans a spec into waves of tasks, assigns the cheapest capable model to each, delegates, reviews and verifies, with hygiene passes, expert panels and UI/UX review. It keeps project docs, status and backlog in one hierarchy. Every session also sets up an hourly watch over its own agents, long runs and the machine.

```bash
claude plugins install tech-lead@phejno-plugins
```

### asystent

One Claude Code session in herdr as your assistant: it delegates work to other sessions, relays your approvals and answers, watches them and brings you only what needs you.

```bash
claude plugins install asystent@phejno-plugins
```
