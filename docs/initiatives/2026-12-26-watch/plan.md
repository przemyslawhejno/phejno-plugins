# tech-lead watch Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every session started with tech-lead sets up a recurring self-check ("watch") of its agents, long runs, ledger and machine, and acts on what changed.

**Architecture:** A second skill in the tech-lead plugin, `tech-lead/skills/watch/SKILL.md`, holds setup, check, reaction and limits. The main skill's `Start of work` loads it at every start. Projects add checks in an optional `docs/watch.md`. No script, hook or scheduler is added: the session schedules a recurring prompt with the harness's tool.

**Tech Stack:** Markdown skills, JSON manifests, stdlib `unittest`.

**Spec:** `docs/initiatives/2026-12-26-watch/spec.md`

## Global Constraints

- Skills: terse imperative English; frontmatter has exactly `name` and `description`; no `model` or `effort`.
- `tech-lead/skills/tech-lead/SKILL.md` stays under 300 lines (242 today).
- One behaviour, one test: extend existing test methods where one already covers the file; no near-duplicates.
- Suite: `python3 -m unittest discover tech-lead/tests` green; `python3 -m unittest discover status-report/tests` untouched and green.
- `plugin.json` and the marketplace entry carry the same version and description.
- The watch never asks the user a question, never produces the owner's status report, never starts work outside the approved plan, and never treats its own firing as user input or approval.
- Commit subjects in the repository's style: `tech-lead 0.5.0: <what>`.

## Review Focus

1. A session with no scheduling tool (no CronCreate, no `/loop`): the skill must say what happens instead (one line to the user, the check runs at each wave checkpoint). Pinned in Task 1's test (`"wave checkpoint"`).
2. A second setup in the same session (resume, compaction): must not create a second schedule. Pinned in Task 1 (`"once per session"`, list before scheduling) and Task 2 (`"after compaction"`).
3. A firing that arrives looking like a user turn: must never count as approval. Pinned in Task 1 (`"never treats its own firing as user input or approval"`).
4. A project without `docs/watch.md`: the common list runs alone. Pinned in Task 1 (`"docs/watch.md"`, `"when present"`).
5. A machine without a battery or with another volume layout: checks are stated as "where the machine has one", with no hard-coded Linux paths as the only way. Reviewer reads the wording; no test.

---

### Task 1: The watch skill

**Files:**
- Create: `tech-lead/skills/watch/SKILL.md`
- Test: `tech-lead/tests/test_skill_docs.py` (new class `WatchSkillTest`)

**Interfaces:**
- Produces: skill name `watch` (invoked as `tech-lead:watch`); project file name `docs/watch.md` with optional line `Interval: <n> min`; default interval one hour.

- [ ] **Step 1: Write the failing test**

Add to `tech-lead/tests/test_skill_docs.py`:

```python
WATCH = SKILL_DIR.parent / "watch" / "SKILL.md"

REQUIRED_IN_WATCH = [
    "once per session",
    "every hour",
    "CronCreate",
    "/loop",
    "wave checkpoint",
    "ledger.py next",
    "docs/watch.md",
    "when present",
    "Interval:",
    "one line",
    "journal.md",
    "never asks the user a question",
    "never treats its own firing as user input or approval",
    "model-manager:model-manager",
]


class WatchSkillTest(unittest.TestCase):
    def test_frontmatter(self):
        fm = frontmatter(read(WATCH))
        self.assertEqual(set(fm), {"name", "description"})
        self.assertEqual(fm["name"], "watch")
        self.assertTrue(fm["description"].startswith("Use when"))

    def test_mentions_required_items(self):
        text = read(WATCH)
        self.assertEqual([s for s in REQUIRED_IN_WATCH if s not in text], [])

    def test_sections_and_length(self):
        text = read(WATCH)
        self.assertEqual(sections(text), ["Setup", "Check", "React", "Answer", "Limits", "Stop or change"])
        self.assertLess(len(text.splitlines()), 80)
```

Use the file's existing helpers (`read`, `frontmatter`, and the function that returns the `## ` headings; name it as it is named there).

- [ ] **Step 2: Run it and see it fail**

Run: `python3 -m unittest tech-lead.tests.test_skill_docs -k Watch` from the repository root (or the form the other tests use). Expected: errors, file not found.

- [ ] **Step 3: Write `tech-lead/skills/watch/SKILL.md`**

Frontmatter: `name: watch`; `description:` starting "Use when" — a tech-lead session starts or resumes work, a scheduled watch prompt fires, or the user asks to stop or re-time the watch. Before writing, load `superpowers:writing-skills` and follow it for wording and description.

Six sections, in this order, with the content of the spec's "Skill" part:

- `## Setup` — once per session: list the session's scheduled prompts; when none is a watch prompt, schedule one recurring prompt, default every hour, off the full hour, with CronCreate (or `/loop` where CronCreate is missing). The prompt text names `tech-lead:watch` and the initiative folder's absolute path. Interval from `docs/watch.md` `Interval: <n> min` when present. One line to the user: the watch is set and how to stop it. With no scheduling tool: say so once and run the check at each wave checkpoint.
- `## Check` — facts read now, never from memory: (1) own agents and background jobs, per the cleanup table of `model-manager:model-manager`; (2) long runs the session started, the result read from the log or the service, not from a progress counter; (3) `ledger.py next`; (4) the open-question queue; (5) the machine: free memory, free disk on the project's volume, mains power where the machine has a battery; (6) the checks of `docs/watch.md`, when present.
- `## React` — act at once within the session's standing rules; examples from the spec; record in `journal.md` only what changed the work.
- `## Answer` — nothing changed: one line. Otherwise what changed and what was done.
- `## Limits` — the four "never" lines of Global Constraints, in those words.
- `## Stop or change` — on the user's word, delete or replace the scheduled prompt, confirm in one line.

- [ ] **Step 4: Run the tests**

Run: `python3 -m unittest discover tech-lead/tests`. Expected: all pass.

- [ ] **Step 5: Commit**

`git add tech-lead/skills/watch/SKILL.md tech-lead/tests/test_skill_docs.py && git commit -m "tech-lead 0.5.0: watch skill, a recurring self-check of agents, long runs, ledger and machine"`

---

### Task 2: Automatic setup, project file, packaging

**Files:**
- Modify: `tech-lead/skills/tech-lead/SKILL.md` (`Start of work`, `Owner decisions` › Status report, `Paths`)
- Modify: `tech-lead/skills/tech-lead/layout.md` (`Hierarchy`, `Project docs`)
- Modify: `tech-lead/.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json` (version `0.5.0`, description)
- Modify: `tech-lead/README.md` (new `## Watch` section after `## Owner decisions`), root `README.md` (tech-lead entry)
- Test: `tech-lead/tests/test_skill_docs.py`, `tech-lead/tests/test_packaging.py`

**Interfaces:**
- Consumes: skill name `tech-lead:watch`, file `docs/watch.md`, `Interval: <n> min` (Task 1).

- [ ] **Step 1: Write the failing tests**

In `test_skill_docs.py`: add `"tech-lead:watch"` to `REQUIRED_IN_SKILL`; add to `SkillDocsTest`:

```python
    def test_watch_is_set_at_every_start(self):
        text = read(SKILL)
        start = text.split("## Start of work")[1].split("## Process")[0]
        for s in ("tech-lead:watch", "new or resumed", "after compaction", "without asking"):
            self.assertIn(s, start)
        self.assertIn("docs/watch.md", read(LAYOUT))
```

In `test_packaging.py`: change the expected version in `test_plugin_json` to `"0.5.0"`; update `DESC` to the new description; in `test_skill_references_exist` also assert `(PLUGIN / "skills" / "watch" / "SKILL.md").is_file()`; in `test_readmes` add `"tech-lead:watch"` and `"docs/watch.md"` to the first tuple.

- [ ] **Step 2: Run them and see them fail**

Run: `python3 -m unittest discover tech-lead/tests`. Expected: the changed tests fail.

- [ ] **Step 3: Edit the main skill and layout**

- `Start of work`, new step 8: "Load `tech-lead:watch` and set the watch up, at every start of work, new or resumed, and after compaction, without asking the user."
- `Owner decisions` › Status report, first bullet: add one sentence — the watch (`tech-lead:watch`) is separate: it is for the session, not a report.
- `Paths`: add `docs/watch.md` to the line listing project files.
- `layout.md`: `watch.md` in the `Hierarchy` tree ("project's extra watch checks, optional") and a bullet under `Project docs`: free-form list of extra checks with their commands, optional `Interval: <n> min`; read by `tech-lead:watch`; never created by tech-lead on its own.
- Keep `SKILL.md` under 300 lines.

- [ ] **Step 4: Packaging and READMEs**

- Description (both manifests and `DESC`): the current text with `; hourly watch over agents, long runs and the machine` inserted before `; optional superdesign mockup provider`.
- Version `0.5.0` in both manifests.
- `tech-lead/README.md` `## Watch`: what it checks, that it starts by itself, default interval, `docs/watch.md`, how to stop it ("stop the watch"), that it is not the status report.
- Root `README.md`: one sentence in the tech-lead entry.

- [ ] **Step 5: Run the suites**

Run: `python3 -m unittest discover tech-lead/tests` and `python3 -m unittest discover status-report/tests`. Expected: all pass.

- [ ] **Step 6: Commit**

`git commit -am "tech-lead 0.5.0: every session sets the watch at start of work; docs/watch.md for project checks"`
