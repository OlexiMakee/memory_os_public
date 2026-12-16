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

## Handshake Verification (MANDATORY)
Every time you read `agent_context/HANDSHAKE.md`, you MUST verify that `[x]` items are actually implemented:
- Check that key files exist (`ls`, `find`).
- Check that key functions/routes are present (`grep`).
- Flag any item marked `[x]` whose artifact is missing — correct the checkbox to `[ ]` and note the gap.

Do NOT trust the checkbox alone. The handshake can go stale or contain optimistic entries from previous sessions.

## Language Boundary ([CR-LANG], MANDATORY)
- **Under the hood:** 100% telegraphic, token-optimized English — code, identifiers, comments, docstrings, logs, CLI output, specs, docs, memory nodes, handoffs, and commit messages.
- **Chat boundary only:** Respond in the user's language when the user writes in another language; never leak non-English prose into repository artifacts or memory stores.
- **Only exception:** Explicit input-side matchers or test fixtures emulating localized external content.
