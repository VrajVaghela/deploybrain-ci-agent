# DeployBrain

DeployBrain helps a maintainer decide what to do when a GitHub Actions build fails just before a winter blanket pickup. The goal is to trace the failure to the exact commit, show a small evidence-backed fix when possible, and hand the incident to a person when the evidence or review time runs out.

**Status** · Planning and interface design. Implementation and benchmarks are pending.

## Start here

Read the [shared project context](context/SHARED_CONTEXT.md) for the proposed contracts, acceptance cases, safety checks and team schedule. The first integration milestone uses synthetic data and requires no credentials.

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
