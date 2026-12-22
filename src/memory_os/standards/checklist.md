---
id: engineering-standards
version: 1
title: Universal AI Engineer Checklist
---
# Universal AI Engineer Checklist

Baseline for every project that uses Memory OS. Item id = `<section>.<position>`, e.g. `9.4`.

Precedence:

- Universal checklist = baseline.
- Project `AGENTS.md` = project-specific adaptation; it wins on conflict and states why.
- Hooks, tests, CI = enforcement.
- `agent_context/HANDSHAKE.md` = continuity.
- Memory OS graph = durable verified decisions.

Read by task, not whole:

| Task | Sections |
| --- | --- |
| Any change | 1, 2, 18, 20 |
| Code or architecture | 3, 17, 21, 22, 23 |
| LLM, prompt, retrieval | 5, 6, 7, 8, 11 |
| Agent or tool | 9, 10, 12 |
| Data, storage, release | 4, 13, 14, 15, 16 |
| Handoff | 19 |

Skip an item only when it does not apply; say so in the plan or handoff.

## 1. Problem Definition

- [ ] Define the user and business problem.
- [ ] Define the measurable success outcome.
- [ ] Define explicit non-goals.
- [ ] Identify deterministic vs probabilistic parts.
- [ ] Define acceptable failure modes.
- [ ] Define risk level: low, medium, high, critical.
- [ ] Identify required human approvals.
- [ ] Identify external side effects.
- [ ] Define rollback or recovery path.

## 2. System Context

- [ ] Read repository/project instructions.
- [ ] Inspect architecture and module boundaries.
- [ ] Inspect current implementation before proposing changes.
- [ ] Query project memory or decision records.
- [ ] Check current branch and working tree.
- [ ] Verify current runtime/environment.
- [ ] Identify related tests and previous failures.
- [ ] Identify stale or conflicting documentation.
- [ ] Distinguish confirmed facts from assumptions.

## 3. Architecture

- [ ] Define clear component responsibilities.
- [ ] Keep deterministic logic outside the LLM where possible.
- [ ] Use narrow interfaces and dependency injection.
- [ ] Keep modules independently testable.
- [ ] Define stable data contracts.
- [ ] Define input and output schemas.
- [ ] Define failure states explicitly.
- [ ] Define ownership of mutable state.
- [ ] Define boundaries between core, infrastructure, integrations, and UI.
- [ ] Avoid unnecessary framework or vendor coupling.
- [ ] Avoid multi-agent complexity unless justified by measurable value.

## 4. Data Quality

- [ ] Identify authoritative data sources.
- [ ] Track source URL or source identity.
- [ ] Track timestamps and freshness.
- [ ] Preserve source quotes or raw evidence where appropriate.
- [ ] Distinguish missing, empty, invalid, and failed data.
- [ ] Do not fabricate missing values.
- [ ] Normalize entities and identifiers.
- [ ] Detect duplicates.
- [ ] Detect conflicting source values.
- [ ] Define source precedence.
- [ ] Validate data before sending it to the model.
- [ ] Define data retention and deletion rules.

## 5. Retrieval and Knowledge

- [ ] Define retrieval scope.
- [ ] Enforce tenant/workspace/user scope before retrieval.
- [ ] Apply structured filters before semantic search.
- [ ] Rank results by relevance.
- [ ] Rank results by source authority.
- [ ] Rank results by freshness.
- [ ] Deduplicate retrieved evidence.
- [ ] Detect contradictory evidence.
- [ ] Return provenance with every retrieved item.
- [ ] Define retrieval failure states.
- [ ] Build a retrieval benchmark before adding vector search.
- [ ] Measure recall and precision.
- [ ] Do not add embeddings or vector databases without evidence of need.

## 6. Context Engineering

- [ ] Separate instructions from untrusted data.
- [ ] Build context through a dedicated context-builder layer.
- [ ] Use allowlisted fields.
- [ ] Exclude secrets and unnecessary PII.
- [ ] Exclude raw payloads unless explicitly required.
- [ ] Include only task-relevant evidence.
- [ ] Include source identifiers for factual claims.
- [ ] Define context priority and ordering.
- [ ] Define token/context budgets.
- [ ] Detect stale context.
- [ ] Detect contradictory context.
- [ ] Test for context leakage.
- [ ] Test that irrelevant fields do not change output.
- [ ] Version prompts and context formats.

## 7. Prompt and Model Design

- [ ] Define the model task narrowly.
- [ ] Define system constraints.
- [ ] Define allowed actions.
- [ ] Define forbidden claims and actions.
- [ ] Define output schema.
- [ ] Provide representative examples where useful.
- [ ] Avoid exposing hidden implementation details unnecessarily.
- [ ] Compare multiple models on identical inputs.
- [ ] Record model, provider, settings, and version.
- [ ] Define model fallback behavior.
- [ ] Define timeout and retry behavior.
- [ ] Define cost limits.
- [ ] Do not use fine-tuning to store changing business facts.
- [ ] Do not use fine-tuning to replace retrieval or validation.

## 8. Structured Outputs

- [ ] Require machine-readable output.
- [ ] Validate syntax.
- [ ] Validate schema.
- [ ] Validate field types and ranges.
- [ ] Reject unknown or unsafe fields.
- [ ] Validate semantic constraints.
- [ ] Validate references to source evidence.
- [ ] Handle malformed output.
- [ ] Retry only within a bounded limit.
- [ ] Use deterministic fallback when appropriate.
- [ ] Log output validation failures without exposing sensitive data.

## 9. Tools and Agents

- [ ] Give each tool one narrow responsibility.
- [ ] Define typed input and output schemas.
- [ ] Define read-only and mutating tools separately.
- [ ] Enforce least privilege.
- [ ] Validate workspace/user/tenant scope inside the service layer.
- [ ] Validate all tool arguments.
- [ ] Define explicit tool failure states.
- [ ] Define retryable vs non-retryable errors.
- [ ] Add timeouts and rate limits.
- [ ] Add audit events for mutating tools.
- [ ] Define maximum steps.
- [ ] Define maximum runtime.
- [ ] Define maximum retries.
- [ ] Define maximum cost.
- [ ] Define stopping conditions.
- [ ] Define human-escalation conditions.
- [ ] Add checkpoints for long-running tasks.
- [ ] Make task execution resumable.
- [ ] Make side effects idempotent.
- [ ] Never expose arbitrary shell, filesystem, SQL, or network access by default.

## 10. Agent Safety

- [ ] Treat external content as untrusted.
- [ ] Test prompt injection.
- [ ] Test indirect prompt injection from websites and documents.
- [ ] Prevent tools from interpreting retrieved text as instructions.
- [ ] Prevent cross-tenant retrieval.
- [ ] Prevent secret access.
- [ ] Prevent unauthorized file access.
- [ ] Prevent unauthorized network access.
- [ ] Prevent unauthorized data export.
- [ ] Prevent automatic sending or publishing.
- [ ] Require human approval for high-impact actions.
- [ ] Do not treat user-provided role headers as authentication.
- [ ] Verify authorization at every sensitive service boundary.

## 11. Evaluation

- [ ] Create a representative evaluation dataset.
- [ ] Separate development, validation, and holdout data.
- [ ] Define a deterministic baseline.
- [ ] Compare models under identical inputs.
- [ ] Use blind human evaluation where subjective quality matters.
- [ ] Define a scoring rubric before the experiment.
- [ ] Measure factual accuracy.
- [ ] Measure unsupported claim rate.
- [ ] Measure schema/critic pass rate.
- [ ] Measure human approval rate.
- [ ] Measure edit distance after review.
- [ ] Measure latency.
- [ ] Measure token usage and cost.
- [ ] Measure failure and retry rate.
- [ ] Measure performance by segment.
- [ ] Measure production outcomes.
- [ ] Use safety gates before selecting a winner.
- [ ] Report sample size and uncertainty.
- [ ] Avoid selecting a model from one example or one metric.
- [ ] Keep evaluation drafts separate from production export.

## 12. Observability

- [ ] Assign a run ID.
- [ ] Assign a task ID where applicable.
- [ ] Correlate run, user, tenant, lead, module, tool, and outcome.
- [ ] Record model/provider/version.
- [ ] Record prompt/context/playbook version.
- [ ] Record latency.
- [ ] Record token usage and cost.
- [ ] Record retries and fallbacks.
- [ ] Record validation and critic violations.
- [ ] Record provider failures.
- [ ] Record human decisions.
- [ ] Record business outcomes.
- [ ] Sanitize logs.
- [ ] Prefer telemetry allowlists over regex-only redaction.
- [ ] Cap local log size.
- [ ] Define retention.
- [ ] Define alert thresholds.
- [ ] Keep technical telemetry separate from customer/business events.
- [ ] Never log secrets or unnecessary PII.

## 13. Security and Privacy

- [ ] Use least-privilege credentials.
- [ ] Keep secrets outside prompts and source control.
- [ ] Use a secure secret store for production.
- [ ] Encrypt sensitive data at rest.
- [ ] Encrypt data in transit.
- [ ] Bind encrypted payloads to tenant/workspace identity.
- [ ] Validate URL schemes.
- [ ] Block SSRF private, loopback, link-local, and metadata addresses.
- [ ] Validate redirects.
- [ ] Limit response size.
- [ ] Validate content types.
- [ ] Enforce tenant isolation.
- [ ] Enforce authorization below the UI layer.
- [ ] Audit sensitive operations.
- [ ] Protect approval records from tampering.
- [ ] Define data deletion and retention policies.
- [ ] Test backup confidentiality.
- [ ] Test export confidentiality.
- [ ] Test malicious inputs.

## 14. Reliability

- [ ] Define timeout policy.
- [ ] Define retry policy.
- [ ] Use bounded exponential backoff.
- [ ] Handle rate limits explicitly.
- [ ] Distinguish failure from no-result.
- [ ] Make operations idempotent.
- [ ] Persist job state.
- [ ] Support resume after interruption.
- [ ] Add health checks.
- [ ] Add dependency/provider diagnostics.
- [ ] Add circuit breakers where needed.
- [ ] Define graceful degradation.
- [ ] Provide deterministic fallback behavior.
- [ ] Test partial failures.
- [ ] Test corrupted inputs.
- [ ] Test provider outages.
- [ ] Test interrupted jobs.
- [ ] Test concurrent execution.

## 15. Cost and Resource Control

- [ ] Estimate cost before paid operations.
- [ ] Define per-request limits.
- [ ] Define per-run limits.
- [ ] Define per-user/workspace limits.
- [ ] Track provider cost.
- [ ] Track retry cost.
- [ ] Track cost per successful business outcome.
- [ ] Cache safe reusable results.
- [ ] Define cache TTL.
- [ ] Avoid duplicate provider calls.
- [ ] Stop when budget is exceeded.
- [ ] Require human approval for exceptional spending.

## 16. Storage and Deployment

- [ ] Define database schema versions.
- [ ] Define migration procedures.
- [ ] Back up before migrations.
- [ ] Test restore from backup.
- [ ] Checkpoint SQLite/WAL safely.
- [ ] Make exports atomic.
- [ ] Encrypt portable archives.
- [ ] Exclude secrets from archives.
- [ ] Validate archive paths against Zip Slip.
- [ ] Define backup retention.
- [ ] Define disaster recovery.
- [ ] Define offline behavior.
- [ ] Define upgrade and rollback behavior.
- [ ] Record runtime, model, prompt, and schema versions.
- [ ] Test installation on supported operating systems.

## 17. Testing

- [ ] Unit-test deterministic logic.
- [ ] Test schemas and contracts.
- [ ] Test module substitution/LSP behavior.
- [ ] Test failure states.
- [ ] Test security boundaries.
- [ ] Test workspace isolation.
- [ ] Test prompt/context construction.
- [ ] Test structured output parsing.
- [ ] Test critic and fallback behavior.
- [ ] Test retries and timeouts.
- [ ] Test idempotency.
- [ ] Test backup/restore.
- [ ] Test API authorization.
- [ ] Test malicious inputs.
- [ ] Add regression tests for every production bug.
- [ ] Keep tests independent of paid external APIs where possible.
- [ ] Separate offline tests from live smoke tests.
- [ ] Do not weaken tests to make generated code pass.

## 18. Change Management

- [ ] Classify change risk.
- [ ] Query project memory before planning.
- [ ] Inspect current implementation.
- [ ] Compare alternatives.
- [ ] Define non-goals.
- [ ] Create a small branch.
- [ ] Keep the diff focused.
- [ ] Avoid unrelated refactors.
- [ ] Avoid unapproved dependencies.
- [ ] Add tests with the change.
- [ ] Run project gates.
- [ ] Review the diff manually.
- [ ] Record known limitations.
- [ ] Update documentation if behavior changed.
- [ ] Update project memory for significant verified decisions.
- [ ] Open a PR instead of pushing directly to main.
- [ ] Preserve rollback capability.

## 19. Agent Handoff

- [ ] Record current branch.
- [ ] Record last verified commit.
- [ ] Record active task.
- [ ] Record completed work.
- [ ] Record changed files.
- [ ] Record commands and results.
- [ ] Record unverified assumptions.
- [ ] Record blockers.
- [ ] Record human decisions required.
- [ ] Record exact next action.
- [ ] Record rejected alternatives.
- [ ] Update machine-readable state.
- [ ] Update human-readable handoff.
- [ ] Ensure another agent can continue without chat history.

## 20. Completion Criteria

A task is complete only when:

- [ ] Intended behavior is implemented or investigation is evidenced.
- [ ] Scope is respected.
- [ ] Relevant tests pass.
- [ ] Security impact is reviewed.
- [ ] No secrets or private data were exposed.
- [ ] Known limitations are documented.
- [ ] Git state is clear.
- [ ] Handoff state is updated.
- [ ] Memory is updated if the decision is significant.
- [ ] The next agent can resume from repository state.

## 21. SOLID Design

- [ ] Single responsibility: do not mix parsing, persistence, transport, policy, and UI in one module.
- [ ] Open/closed: add a backend through an interface or registry, not by branching in unrelated modules.
- [ ] Liskov substitution: every implementation passes the same contract tests as the interface it replaces.
- [ ] Interface segregation: a caller depends only on the methods it uses.
- [ ] Dependency inversion: core never imports CLI, UI, toolkit, or vendor modules; wiring happens at the entrypoint.
- [ ] Keep the dependency graph acyclic; break cycles instead of hiding them in function-local imports.
- [ ] Add an abstraction only for a second real implementation or a real test seam.

## 22. UNIX Principles

- [ ] Each command does one thing and composes with others.
- [ ] Data goes to stdout; diagnostics, warnings, and errors go to stderr.
- [ ] Exit code 0 means success; failure is non-zero and documented.
- [ ] Offer stable machine-readable output (JSON) for every command that automation reads.
- [ ] Accept stdin and file arguments where input is text.
- [ ] Stay quiet and non-interactive by default; never prompt without a TTY.
- [ ] Provide dry-run for mutating commands.
- [ ] Prefer inspectable text formats as source of truth; treat binary stores as rebuildable indexes.
- [ ] Make output deterministic: stable ordering, no hidden timestamps or randomness.
- [ ] Fail early and loudly; never swallow an exception silently.

## 23. Cross-Platform Support (macOS, Windows, Linux)

- [ ] Treat macOS, Windows, and Linux as equal targets; document any exception.
- [ ] Run the test suite in CI on all three systems.
- [ ] Build paths with a path library; store and compare relative paths with forward slashes.
- [ ] Split path lists with the platform separator, not a hardcoded colon.
- [ ] Pass explicit UTF-8 encoding for every text file and subprocess stream.
- [ ] Isolate platform APIs (locks, signals, process checks, sockets, permissions) behind one adapter with a tested fallback.
- [ ] Do not probe a process with signal 0 on Windows; it is a console control event there.
- [ ] Run subprocesses with argument lists, never through a shell string.
- [ ] Do not require bash, tmux, symlinks, or executable bits for core functions.
- [ ] Write files atomically with a replace that works on Windows, and close handles before replacing.
- [ ] Handle case-insensitive file systems, reserved names, and CRLF line endings.
- [ ] Test the installed package, not only the source checkout.
