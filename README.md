# DeployBrain

DeployBrain helps a maintainer decide what to do when a GitHub Actions build fails just before a winter blanket pickup. The goal is to trace the failure to the exact commit, show a small evidence-backed fix when possible, and hand the incident to a person when the evidence or review time runs out.

**Status** · Track C's bounded investigation and pinned Git evidence reads run offline with scripted inputs. Team integration, candidate validation and live providers remain pending.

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

The [shared types](src/deploybrain/contracts.py) and proposed read boundary await producer and consumer review. See [contributions and test evidence](CONTRIBUTIONS.md).

### Pinned evidence handoff

Inject [GitHubSource](src/deploybrain/agent/github.py) as the source port. Track A must provide a `ReadTransport` bound to the verified installation, repository, attempt, incident, session, failing SHA and path, plus a sensitivity check that explicitly approves unchanged text. Only [offline doubles](tests/agent/git_fakes.py) exist here. Local marker checks alone cannot establish that live data is safe.

The proposed transport accepts an object kind, full SHA and remaining seconds. Enforce time and response-size limits during I/O. Return the original scope, actual object ID and an explicit completeness flag with [commit metadata and file hunks](https://docs.github.com/en/rest/commits/commits#get-a-commit), [nonrecursive trees](https://docs.github.com/en/rest/git/trees#get-a-tree) or [decoded blob bytes](https://docs.github.com/en/rest/git/blobs#get-a-blob). Refuse partial pages, truncation, redaction and unavailable objects. Never retry against a branch. The reader rechecks time and lease between calls.

- **E2** requires one parent and one modified allowed file. The reader verifies both trees, [applies the exact hunks](src/deploybrain/agent/patch.py) to the parent bytes and checks the reconstructed size and [Git blob ID](https://git-scm.com/book/en/v2/Git-Internals-Git-Objects) against the failing tree. This does not issue E3.
- **E3** requires an explicit file read. Every directory must resolve uniquely to a tree and the final entry to a `100644` blob. The reader verifies the byte count and Git ID. The private receipt retains the exact UTF-8 text, mode, scoped path, blob ID and SHA-256 digest. Either read can come first. Both receipts must identify the same head blob.

The pilot accepts SHA-1 repositories, ASCII Python paths under `src/` up to 255 characters and six nested directories, and safe nonblank UTF-8 text up to 8 KiB per file and rendered patch. Diff verification requires LF-terminated versions. Multi-file commits, renames and unsupported evidence stop the investigation. For the sample path, a successful diff uses nine transport reads including the parent blob. An explicit file read uses five more including the head blob.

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
