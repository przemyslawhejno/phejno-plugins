# Lens review: security, wave 3

Scope: task 7 at `f4f3a53`. Paths are relative to `asystent/` in the lane 2 worktree; `composer.py` is included where Task 7 depends on it. By reading only: nothing was run and no scenario below was reproduced.

## Task 7: Sessions and dialogs

Critical 0, Important 3, Minor 8. The task is blocked by the Important ones.

### Important

1. **`rebind` hands an approved assignment to any free Claude session.** `scripts/sessions.py:121-131`, `:210-224`.
   The target only has to be a Claude session with an id that is neither the assistant nor another assignment's. Nothing checks that it continues this assignment. It is accepted when the old session is still alive, when the target is a never-adopted session in another project, and when the assignment never had a session at all. The next `flush_all` then types the queued brief or approval there, `/tech-lead:run --auto` included, with the owner's words. This breaks R5 (nothing is typed into sessions not adopted) and R20 (an approval is not carried over). A wrong pane id from the assistant is enough.
   Fix: in `rebind`, refuse unless all of these hold:
   - the assignment was tied before (`session_id`, or `agent` with `pane_id`);
   - the old session is not live under another session id;
   - the target has the same session id, the same pane id, or the same non-empty name as the assignment;
   - the pane's `cwd` (`pane get`) is inside the assignment's project, and a missing `cwd` refuses.

   A resume in a new, unnamed tab under a new id cannot be proved: refuse it, or accept it only through an explicit argument that stands for the owner's word, as `force` does in `open`.
   Remaining risk: the owner's own new session in the same pane and folder looks the same as `/clear`. The refusal text or the skill should have the assistant confirm it with the owner.
   Tests: unrelated session; old session still live; assignment never opened; same pane in another folder. Each leaves the register unchanged.

2. **An answer can reach a later dialog.** `scripts/sessions.py:143-165`, `:259-265`.
   The fingerprint covers the session id and the text, not the occurrence. Two ways it fails:
   - *The same question asked again.* A session asks "Continue? 1 Yes 2 No" twice, about different things explained above the dialog. The owner answers the first in the tab, then the assistant sends the answer it holds, and it approves the second. The fingerprint is equal.
   - *The key sent twice.* The typing lock is released as soon as `send-keys` returns. A second `answer_dialog` waiting on the lock can still read the old screen and pass every check. Its key then lands on whatever is drawn next. If that is a permission prompt queued behind the question, `1` is "Yes" (`fixtures/permission-bash.ansi`).

   Fix: add the agent's `state_change_seq` to the hash in `_dialog`, and refuse if it is missing. After `keys`, keep the lock until the screen no longer shows that fingerprint, for at most about 2 s. If it is still there, raise `Refused` saying that the key was sent and must not be repeated. Because the waiting call then reads a new screen, it is refused.
   A herdr restart can repeat the number (spikes), but the text and session must then match too; that remainder is acceptable.
   Tests: same screen with a higher `state_change_seq` gives "changed"; two concurrent answers with the redraw delayed send one key.

3. **The owner is not shown everything the option says.** `scripts/composer.py:57-62`, returned by `scripts/sessions.py:134-140`.
   After the first option, every line that is not a numbered option is dropped: descriptions, and the rest of a label that wraps. An option "Tak" described as "usuwa też stare dane" reaches the owner as "Tak". The fingerprint covers the hidden text, so the check passes and the owner's authority is given to something they did not see. Options with short labels and the consequence in the description are the normal form of `AskUserQuestion`; `fixtures/question-single.ansi` has them.
   Fix: collect the lines after each option into a `description` on that option (a wrapped label may land there too; nothing may be lost), and have the `dialog` command of Task 8 print it.
   Test: the fixture returns both descriptions; a wrapped label is returned whole.

### Minor

- `scripts/sessions.py:106-117`: `adopt` accepts an assignment that already has approvals or a queued brief. The adopted session would then get that brief as approved work, before the reporting rules (R19e). The planned `adopt <target> --title` creates a fresh assignment, so no planned command reaches this. Fix: refuse when `approvals` or `messages` is not empty.
- `scripts/sessions.py:70`, `:112`: "already has a session" looks only at the saved session id. After `/clear` in the worker the old session is not recognised, so a second brief can open another session under a new name while the first still works. Fix: also resolve with `session_id: None`, as `_free_session` does, and say "use rebind".
- `scripts/sessions.py:156-165`: `focused` is not checked, though delivery does check it. If the owner is answering in that tab, both keys can go in. Fix: refuse unless `focused` is `False`, with "the owner is in that tab".
- `scripts/sessions.py:66-67`: a relative project passes `isdir` against the assistant's folder, but herdr may resolve `--cwd` against its own, so an approved session could start elsewhere. Fix: require `os.path.isabs(project)`.
- `scripts/sessions.py:239-240`: a left tab whose `cwd` is missing counts as being in the project. Fix: treat a missing `cwd` as a mismatch and open a new tab.
- `scripts/composer.py:53`: `"enter to select" in shown[-1]` accepts any last line containing the words. Edit and plan-approval prompts were never captured (spikes), so the exact footer is the safer test. Fix: compare the whole line with the known footer; anything else stays `other`.
- `scripts/sessions.py:215`: the assistant is recognised by session id only. Between its own `/clear` and the hook that updates the register, it can be adopted or rebound to. Fix: also refuse when the target's pane is the registered assistant's pane.
- `scripts/sessions.py:276-280`: the title goes to herdr's sidebar with control characters intact, and a NUL raises `ValueError` after the session has started. Fix: replace control characters with spaces before calling `label`.

### Checked, no finding

- **Permission or trust prompt taken for a question:** not with the captured prompts. The block starts after the last full-width rule, must begin with `Ask ·` and must end in the question footer. Command text in a permission prompt is indented, so it cannot form that rule, and the prompt's own footer comes last. A numbered line inside the question or a description breaks the 1..n sequence and gives `other`. Multi-select and multi-question dialogs give `other`.
- **Key:** must equal the number of a listed option, so `enter`, `esc`, combined keys and the free-text option are refused. One key is sent.
- **Another session:** the id is part of the fingerprint, and agents and screen are read again under the lock. A replaced session, also with an identical dialog, is refused. A session without an open assignment gets no key.
- **Opening without approval:** both an approval and a queued brief are required, under one lock, before anything is created. Trust prompts are left to the owner.
- **Adoption** adds no approval, and its text says that it approves nothing.
- **Injection:** herdr gets an argument list, without a shell. The session name has a strict pattern; label and project are values of their own options; the title follows `task=<id>`. Nothing from the assignment reaches Claude's command line, and no permission mode is passed (R8a). The launcher path in the adoption text is shell-quoted.
- **Rebind against a flush under way:** the old session's typing lock closes the wave 2 remainder.

### Assumptions

- `pane read --source visible` returns the live bottom of the screen even when the owner has scrolled the pane. If it returns the scrolled view, old text could be read while a key goes to the live prompt. Check in Task 11.
- herdr drops an agent's name when its Claude exits. If the name stays with the pane, a session the owner starts there after declining the trust prompt would receive the approved brief, because until an id is known the target is name plus pane. Check in Task 11.
- `state_change_seq` is present in `agent list`, as the plan for Task 6 relies on.
