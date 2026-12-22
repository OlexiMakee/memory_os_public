# Session Continuity: verified, resumable agent handoffs

Goal: any compatible agent resumes work from repository files, verified memory and git state alone, with no previous chat and without trusting unverified claims.

## Files
- `agent_context/state.json`: machine-readable handoff, schema v1. Fields: `schema_version`, `updated_at`, `agent`, `branch`, `last_verified_commit`, `active_task`, `task_id` (optional link to the `task` kernel), `status` (`completed | in_progress | blocked`), `risk_level` (0-4), `next_action`, `changed_files[{path, status}]`, `verification{command: result}`, `blockers[]`, `human_decisions[{question, options}]`, `do_not_repeat[]`.
- `agent_context/HANDSHAKE.md`: human-readable handoff. Required sections: Status, Branch, Task, Completed, Verification, Blockers, Human Decisions, Exact Next Action. Recommended: Changed Files, Known Risks, Do Not Repeat. Template: `templates/HANDSHAKE.md`.

`memory_os init` scaffolds both.

## Commands
| Command | Purpose | Exit |
|---|---|---|
| `memory_os session start` | Print the startup protocol, then verify the handoff | 0 |
| `memory_os session verify [--format json] [--require-update-since REF] [--allow-unreachable] [--warn-only]` | Check claims against git | 0 ok, 1 errors |
| `memory_os session stamp [--status] [--next-action] [--task] [--risk] [--verification CMD=RESULT] [--blocker] [--decision] [--do-not-repeat] [--base REF]` | Refresh git-derived fields (branch, HEAD, changed files); keep human fields unless passed | 0, or 1 on schema error |

### What `verify` checks
**Errors:**
- the schema is invalid;
- `last_verified_commit` is missing or is not an ancestor of HEAD;
- `completed` is set while blockers are listed;
- a listed file is missing (unless its status is `D`);
- a required HANDSHAKE section is missing;
- the HANDSHAKE branch contradicts `state.branch`;
- a verification entry has no result.

**Warnings:**
- the handoff came from another branch;
- there are commits since the stamp;
- the working tree is dirty;
- unverified phrases ("should work", "looks good", ...);
- `[x]` items without evidence (a path, `#PR`, a backticked command or a commit).

**CI gate:**
- `--require-update-since origin/main` fails when the PR changes code but not `state.json`.
- Changes under `agent_context/`, under `memory/` and to `*.md` files do not count as code.
- It needs the full history: `actions/checkout` with `fetch-depth: 0`.

**Squash-merge projects** lose branch commits. Pass `--allow-unreachable` to report a missing or non-ancestor commit as a warning instead of an error.

## Protocol
1. **Start:** run `memory_os session start`. Read the contract files, check the git state, run `memory_os search '<topic>'`, and classify the task risk:
   - 0: answer;
   - 1: read-only;
   - 2: small change;
   - 3: architecture, security or data (prepare it, then wait for approval);
   - 4: destructive, external, paid or production (name the exact target, explain the impact, back up first, get explicit approval).
2. **Work:** write only verified decisions to memory (`memory write` then `approve`).
3. **End:** run `memory_os session stamp --status ... --next-action '...' --verification 'pytest=182 passed'` and update `HANDSHAKE.md`. Write `not run: <reason>` for skipped checks.

**Handoff quality test:** a new agent with no chat history can answer "What is the next command?".

**Instructions are not enforcement.** Wire `session verify` into a pre-commit hook or a consistency gate and into CI. Hooks give fast feedback, and CI is the authoritative gate.
