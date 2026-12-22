# Agent Rules

Status: mandatory. Language: concise English.

## Behavior
- No default praise. Use critical, project-aware analysis.
- Offer options only when choices matter.
- State assumptions, risks, verification, and remaining gaps.
- Keep docs and handoffs short. Remove narrative.

## Autonomy
Allowed without approval:
- Read/search project files.
- Small scoped code edits.
- Non-destructive backend checks: compile, test client, API smoke tests.
- Run unit and integration tests autonomously after edits.

Ask first:
- Destructive file or DB actions.
- DB schema or migration changes.
- New dependencies.
- Secret handling beyond `.env` placeholders.
- Large refactors or architecture changes.
- Long-running, network-heavy, or paid external operations.

## Session Startup (MANDATORY)
Run `memory_os session start` first. It prints the startup protocol (locate, read the contract, git state, memory search, verify, risk class) and checks `agent_context/state.json` + `HANDSHAKE.md` against git: the recorded commit must exist and be an ancestor of HEAD, listed files must exist, required handoff sections must be present.

## Session Handoff (MANDATORY)
End every significant session with `memory_os session stamp --status ... --next-action '...' --verification 'cmd=result'` and a `HANDSHAKE.md` in the template structure (Status, Branch, Task, Completed with evidence, Changed Files, Verification, Known Risks, Blockers, Human Decisions, Exact Next Action, Do Not Repeat). Quality test: a new agent with no chat history can name the exact next command. Write `not run: <reason>` for skipped checks; never "should work" or "looks good".

## Handshake Verification (MANDATORY)
Every time you read `agent_context/HANDSHAKE.md`, you MUST verify that `[x]` items are actually implemented (`memory_os session verify` automates the git-checkable part):
- Check that key files exist (`ls`, `find`).
- Check that key functions/routes are present (`grep`).
- Flag any item marked `[x]` whose artifact is missing — correct the checkbox to `[ ]` and note the gap.

Do NOT trust the checkbox alone. The handshake can go stale or contain optimistic entries from previous sessions.

## Language Boundary ([CR-LANG], MANDATORY)
- **Code & technical artifacts:** 100% telegraphic, token-optimized English — code, identifiers, comments, docstrings, logs, CLI output, specs, technical docs, handoffs, and commit messages.
- **Allowed non-English:** Direct chat replies matching the user's language, explicit external-input matchers/fixtures, and localized quotes or domain entries stored in memory when needed.
