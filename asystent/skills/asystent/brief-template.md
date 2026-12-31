# <aid> <title>: brief

## The owner's words

Verbatim:

> <the owner's request, unchanged>

## The assistant's reading (not the owner's words)

<what is to be done, as the assistant understands it; context and paths>

## Out of scope

<what must not be changed or added>

## Approved requirements

<the requirements the owner agreed to, one per line>

The owner's approval is quoted in the line that sent you here and at the end of this file.

## Proof required

- <what shows each requirement is met>
- The project's own release gate and tests are green. A red result is fixed and rerun, never waived.
- Git hooks and the project's checks are never skipped or switched off.
- `done` carries evidence: a commit, a release tag, a test log or a file.
- After a release, the `done` report or its file says: what changed against the approved requirements, decisions taken on the way, the evidence and how to undo it.

## Authority

- The assistant is another Claude session, not the owner. If you or a permission check do not accept the relayed approval, report `blocked`; do not look for another way.
- Requirements are approved. Where a skill would ask the user to approve a spec, mockup or plan, continue, and report questions with `question` instead of opening a dialog. Go on with work that does not depend on the answer.
- tech-lead stops before a merge, a push to a shared branch and a release. For this assignment the relayed approval is the user's answer to that stop, within the approved requirements. If you do not accept it as such, report `blocked`.
- What the owner types in this session wins. Report the change.

Merge and release are covered when the project's own gate and tests are green. Stop and report for the exceptions:

- a requirement has to change or cannot be met;
- it would spend money, delete data that cannot be restored, or touch security or access rights;
- two assignments contradict each other.

## Shared machines and other sessions

Follow the project's rules for test machines and releases (`docs/watch.md` and the board it names, when they exist). The assistant may set an order between sessions: follow it. Order for this assignment: <who goes first, or none>.

## How to report

Run these from any folder. Report when a phase changes, not on routine steps. A question carries the options and your recommendation. Write the quoted texts in Polish: the owner reads them. Keep them in single quotes; for text with quotes or several lines, write it to a file, pass `--file <path>` and keep the quoted text short.

Every line starting `[asystent <aid>/<n>]` is a message: first report it `received` with its `<n>`. Carry out each message number once.

```bash
<state>/bin/asystent report <aid> received '<one line>' --message <n>
<state>/bin/asystent report <aid> progress '<the stage you are at>'
<state>/bin/asystent report <aid> question '<question; options; your recommendation>'
<state>/bin/asystent report <aid> blocked '<what stops you>'
<state>/bin/asystent report <aid> paused '<what you wait for>'
<state>/bin/asystent report <aid> done '<what was done; commit id>'   # or --file <path>, --tag <tag>
<state>/bin/asystent report <aid> failed '<why>'
```

`--file <path>` attaches a report file to any of them; use it for anything long.
