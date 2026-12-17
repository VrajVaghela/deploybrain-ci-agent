# DeployBrain

DeployBrain helps a maintainer decide what to do when a GitHub Actions build fails just before a winter blanket pickup. The goal is to trace the failure to the exact commit, show a small evidence-backed fix when possible, and hand the incident to a person when the evidence or review time runs out.

**Status** · Track C's bounded investigation loop runs offline with scripted inputs. Team integration, candidate validation and live providers remain pending.

## Start here

Read the [shared project context](context/SHARED_CONTEXT.md) for the proposed contracts, acceptance cases, safety checks and team schedule. The first integration milestone uses synthetic data and requires no credentials.

## Run the offline investigation tests

From the repository root with Python 3.12 and pytest installed, run `python -m pytest -q tests/agent`. The [fixtures](tests/agent/fakes.py) use synthetic logs and source, a simulated clock, scripted replies and an in-memory recorder. The loop has no writer.

| Scripted case | Requests | Reads | Result at the worker boundary |
|---|---:|---:|---|
| 17:30 IST, log path absent | 3 | 2 | One unvalidated candidate with E1, E2 and E3 |
| Same target, file read skipped | 2 | 1 | One unvalidated candidate with E1 and E2 only |
| 17:45 IST review cutoff | 0 | 0 | `review_closed` |
| ML fixture at 0.74 with a 0.75 threshold | 0 | 0 | `low_confidence` |

The worker calls [`investigate(input, ports)`](src/deploybrain/agent/loop.py) inside a fresh [session](src/deploybrain/agent/ports.py). Keep the candidate and read receipts in memory through validation, then close the session. Only the worker advances incident state. Never display an unvalidated replacement. The unread case preserves missing evidence for the future V3 check. No policy verdict or CI result is available yet.

The [shared types](src/deploybrain/contracts.py) cover the C1 handoff and await producer and consumer review. See [contributions and test evidence](CONTRIBUTIONS.md).

## Pilot scenario

A change rejects an allocation of 12 blankets when exactly 12 are available. Before the 17:45 IST review cutoff, the maintainer should see the failing check, triggering change, verified source and a candidate diff. A request for 13 must still be declined. At the cutoff, the coordinator should receive a handoff for the 18:00 pickup.

A policy check can establish that a change is small and grounded. Independent tests on the candidate commit establish which checks pass. A maintainer decides whether to merge.

## Planned ownership

| Track | Scope | First proof |
|---|---|---|
| A | Ingestion and infrastructure | One signed failed attempt with redacted evidence |
| B | Classification and evaluation | Eligible and abstained routes with a reproducible benchmark |
| C | Agent and safety | A grounded candidate and rejection of an unread target |
| D | Observability, replay and delivery | An ordered incident timeline and a clear handoff |

Use focused branches and include tests, observed results and limitations in each pull request. Coordinate shared contract changes with the affected tracks. Keep credentials, raw logs and private planning materials out of Git.
