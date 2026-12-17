# DeployBrain · team context

**Winter Hacks · 17–20 December 2026 · proposed integration contract v1**

This file describes the target and how four contributors can work independently. All project paths below are relative to the repository root unless specified. Confirm paths, Python version and contracts in the first team review. Once merged, keep this file, the shared types and their tests in sync. Track actual implementation and measurements in the README and pull requests.

## 1. One incident everyone can reproduce

A student maintainer has until **17:45 IST** to review a broken change before a winter blanket drive's **18:00 pickup**. A GitHub Actions check fails because a request for exactly 12 blankets is rejected when 12 remain. Show which change caused the failure, what a maintainer could review and when the coordinator should take over. This is a fictional pilot using synthetic counts.

Use a dedicated demo repo with a known-good parent, one regression changing an inclusive comparison to a strict comparison in `src/dispatch/allocation.py`, and unchanged tests. The application under test should accept 11/12 and 12/12, decline 13/12 and decline 1/0 (requested/available). Keep the solution and expected test verdicts out of model prompts.

**Full target** · Signed failure → sanitized exact-attempt evidence → six-class prediction with confidence → bounded Bedrock investigation → deterministic validation → one verified draft PR or human handoff. Stream safe observations to the dashboard. Aim for a warm median of 60 seconds from webhook receipt to outcome. Measure CI separately. No auto-merge, deployment, inventory mutation or dispatch authorization.

## 2. Who changes what

Proposed Python 3.12, one dependency lock, pytest, one deployable image. Use `src/deploybrain/` for the package. Root folders include `tests/`, `training/`, `benchmark/`, `migrations/` and `ops/`. Each contributor owns tests for their subsystem.

| Track | Primary responsibility | First handoff |
|---|---|---|
| A · ingestion and infrastructure | FastAPI, worker orchestration, GitHub App auth and read-only transport, attempt logs, cleaner, S3, Docker and EC2. Coordinates `contracts.py` and the lockfile. | One synthetic failed attempt with safe E1, clock and configured scope. Then a signed real failure. |
| B · ML and evaluation | Classifier, route eligibility, model card, training and benchmark runner. | One eligible and one abstained route. Keep scripts and fixtures separate from the trained model. |
| C · agent and safety | Hand-written Python loop, Bedrock adapter, pinned source and diff reads, deterministic policy and separate draft publisher. | Scripted grounded candidate plus unread-target rejection. Then a real tool round trip and, when qualified, a draft. |
| D · observability and delivery | SQLAlchemy migrations, ledger, event sink, read projections, Streamlit, replay, telemetry, video and submission package. | Render one incident and ordered events. Provide an in-memory recorder for integration tests. |

A wires the stages and owns state transitions. D persists them and assigns event order. B decides whether the evidence warrants investigation. C enforces its own limits and write gates. Share one types module at `src/deploybrain/contracts.py`. Review contract changes with both producer and consumer before merging. Avoid parallel copies of types, transports and database schemas.

## 3. Interfaces to agree first

Use an opaque internal `incident_id`. GitHub IDs are decimal strings, attempt is a positive integer, SHA is full length and times are timezone-aware UTC. Keep trusted identity and authorization outside model control.

| Boundary | Proposed contract |
|---|---|
| A → B, C | `AttemptKey(repository_id, workflow_run_id, run_attempt)` and `CleanedLog(incident_id, attempt, repo, head_sha, failing_path, text, evidence_ids, cleaner_version)`. The path can be null. Treat it only as a hint. |
| B → A → C | `classify(log_text) → (category, confidence)` for ML. Return `Route(incident_id, mode, category, confidence, threshold, model_version, evidence_ids, eligible, reason)`. Rule scores and thresholds are null. |
| A → C | `InvestigationInput(log, route, session_id, allowed_path, review_closes_at, job_deadline, limits)`. Inject clock, lease and budget guard, source reader, inference adapter and event sink. Stop on mismatched identity, ineligible route or expired authority. |
| C → A | `investigate(input, ports)` returns an in-memory `Candidate(path, new_content, session_id, evidence_ids)` or `Handoff(reason, evidence_ids)`. A calls C's validator in the same session. C retains the original bytes and executor receipts privately until validation finishes, then discards them. |
| C → D | `emit_step(incident_id, session_id, kind, tool, summary, evidence_ids, duration_ms, usage)`. Persist safe facts only. Nullable usage carries available token counts and call ordinal. D adds sequence and server time. |
| C → A → D | `Validation(checks, candidate_digest, safe_diff, evidence_ids, reason)`. Record each gate as pass, fail or skipped. Suppress the diff on failure. Full replacement content stays in memory. |
| A → D | Store archive digest and private receipt per attempt. Expose only a safe status. D supplies a separate replay namespace and a unique publication intent store. |

**HTTP** · A verifies the raw HMAC-SHA256 signature at `POST /webhooks/github` before parsing. Accept only the configured repo, installation, branch and workflow for a completed failed push. Return 202 after durable enqueue, 200 for verified duplicates, 401 for invalid signatures. D consumes private authenticated `GET /api/v1/incidents`, `GET /api/v1/incidents/{id}` and `GET /api/v1/incidents/{id}/events?after=N` with an exclusive sequence cursor. Dashboard reads never start work.

**Ledger** · One receipt per delivery ID with the original body digest, one job per attempt key. Conflicting reuse of a delivery ID is an error. A rerun is a new attempt. A worker claims work under a renewable lease. Keep external calls outside transactions. Use SQLite for local single-worker tests and PostgreSQL with conditional ownership checks before live publishing.

**States** · `queued → collecting → routing → investigating → validating`. Stop at `preview_ready` or proceed through `publishing → draft_opened`. On uncertain writes enter `reconciling` for read-only recovery. Any stage may end at `needs_review` with a reason, observed effects and next action. Never promote an old preview into a write.

## 4. Investigation and publication rules

**A** verifies the failed attempt, selects its job and step, bounds the log archive and strips noise and secrets. Keep E1 with line references. Store raw logs only for an authorized controlled repo in a private encrypted S3 bucket. Never log raw deliveries, signed URLs or credentials. Respect the dated campaign cutoff before inference and before further actions. A simulated clock is for labeled tests only.

**B** keeps six stable labels — `dependency_conflict`, `test_failure`, `compilation_error`, `environment_misconfiguration`, `out_of_memory`, `timeout`. Only test and compilation failures can enter investigation initially. Compare TF-IDF logistic regression with calibrated LinearSVC on real permitted logs. Group duplicates and repositories before splitting fit, calibration, threshold and final test sets. Keep fixtures out. Check calibration and support per class. Proposed starting gate is ≥0.75 with ≥90% accepted precision over ≥30 accepted independent cases per enabled class on both threshold and final sets. Freeze before final evaluation. An uncertain ML decision ends in review. In rule preview allow only an unambiguous pytest assertion with a test frame and expected/actual evidence, or a syntax diagnostic with file and line. If training is infeasible, select `rule_preview` at startup with publication disabled. Never substitute a rule after a low score.

**C** uses exactly three tools. Use boto3 Bedrock Converse with a running message history. Match each read result to its tool call ID. Treat logs, code, diffs and returned text as untrusted. Bind repo, SHA, attempt and session in Python. Limit the loop to six total provider requests including retries, at most one tool per response, one proposal and the earliest of 45 seconds, job deadline or campaign close. Reserve budget before calls. Reject unknown keys, malformed or repeated calls, incomplete output, stale responses and expired authority.

1. `read_diff()` provides E2, the complete relevant single-parent change at the failing SHA.
2. `read_file(path)` provides E3 only after a complete safe read of an allowed regular blob at that SHA. Bind path, blob ID, digest and session. Either read can come first.
3. `propose_fix(path, new_content)` ends inference. Python derives evidence references and passes the proposal to validation. The model has no write capability.

**Gate A** · Check in order. V1 valid session, lease and unique candidate. V2 exact allowed path. V3 complete same-session read and matching existing regular blob. V4 matching changed hunk and SHA. V5 safe UTF-8 LF text ≤8 KiB per version. V6 substantive change. V7 at most 20 inserted plus deleted lines, 25% of original lines and two hunks. V8 valid Python and approved edit policy. V9 verifiable evidence and review still open. Stop at first failure. For this pilot restore only the verified parent comparison while preserving operands and all other behavior. Never execute proposed code in the service.

**Gate B** · Only a fresh signed live run with qualified ML, verified archive, real Bedrock, current failed base, explicit write enablement and an isolated secret-free demo repo may publish. Review all workflow triggers first. Reserve one intent per repository, base branch and SHA. Recheck time, lease and base before each mutation. Create a new branch and draft, verify the returned head, base and draft state. Reconcile lost responses without repeating writes. A human reviews. Show CI unknown until unchanged checks are independently verified on the candidate SHA.

**D** shows the symptom, cutoff, source modes, evidence, route, safe observations, gate results, CI and next action. Never persist thoughts, full prompts, tool payloads or raw source in the trace. Offline replay uses a versioned synthetic bundle with fixed clock, pinned source and diff, scripted replies and verified digests. No credentials, network or writer. A fresh S3 analysis is a separate recorded-input preview with potentially different results.

## 5. First integration tests

| Case | Expected result | Forbidden effect |
|---|---|---|
| 17:30, eligible preview, null log path, E1 → E2 → E3 → one valid proposal | `preview_ready / preview_only`, one comparison changed, CI unknown | Any Git write |
| Same allowed existing target with E2 but no E3 | `needs_review / policy_rejected`, V3 fails after V1 and V2 pass | Fetching missing proof during validation, displaying the rejected diff or writing |
| ML score 0.74 at threshold 0.75 | `needs_review / low_confidence` | Rule fallback or inference |
| 17:45 or later, 18:00 pickup | `needs_review / review_closed`, coordinator fallback | New inference or Git write |
| Repeat delivery, then rerun | Same attempt deduplicated, rerun gets its own incident | Second draft for the same base SHA |
| Lost PR response | Verify existing draft or `needs_review / publication_unknown` | Blind retry |
| Injection in log, duplicate tool ID, sixth request exhausted, or rejected edit | Safe stop with bounded calls and a reason for each test | Seventh call, unsafe output or unauthorized action |

## 6. Evidence and delivery

- **Thu 17** · Agree contracts and run the first fixture across all tracks with test doubles. Check data and authorized AWS access early.
- **Fri 18** · Connect real evidence and investigation. Decide ML viability by noon. Rehearse preview, refusal and late handoff together.
- **Sat 19** · Attempt the gated draft, run benchmarks and record a rough cut. Prioritize Bedrock and S3. Add EC2 and CloudWatch where working and demonstrable.
- **Sun 20** · Freeze by noon. Show AWS use and the seasonal decision in a YouTube demo under three minutes. Check the public repo, video and writeup signed out. Target one submission by 20:00 IST and confirm the form deadline. Follow the [official brief](https://www.wemakedevs.org/aws/winter) and [rules](https://www.wemakedevs.org/aws/winter/rules).

Show the pickup decision (D), exact failed attempt and AWS receipt (A), classification (B), agent reads and V3 refusal (C), then the late handoff (D). Label scripted inputs and simulated clocks on screen.

Use individual Git identities, focused branches and teammate reviews. In `CONTRIBUTIONS.md` link each owner's files, commits or PRs, tests, metric, limitation and demo segment. Credit third-party work, licenses and AI tools used, including Codex for planning. Keep credentials, raw logs and personal records out of Git.

B's benchmark should separate synthetic, recorded and live cases. Report A's time to evidence and retained causal lines, B's held-out macro F1 and abstention, C's V3 blocks per unread challenge and confirmed repairs per draft, D's median and p95 duration plus measured usage. Show sample sizes, false blocks, failed and unknown results. Zero denominator means N/A. A preview lets a maintainer inspect the proposal. Claim a repair only after independent checks on the candidate commit.
