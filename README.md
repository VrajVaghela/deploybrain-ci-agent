# DeployBrain

DeployBrain helps a maintainer decide what to do when a GitHub Actions build fails just before a winter blanket pickup. The goal is to trace the failure to the exact commit, show a small evidence-backed fix when possible, and hand the incident to a person when the evidence or review time runs out.

**Status** · The [offline worker](#run-the-offline-worker) takes a signed test delivery through the local classifier, investigation and validation to a durable preview or handoff. The separate [Bedrock pilot](#run-the-synthetic-bedrock-pilot) supports opt-in live inference on synthetic data. Only offline tests have been verified. Live publication is disabled.

## Start here

Read the [shared project context](context/SHARED_CONTEXT.md) for the proposed contracts, acceptance cases, safety checks and team schedule. The first integration milestone uses synthetic data and requires no credentials.

## Architecture

In the webhook service, a verified delivery starts the investigation workflow. The service checks eligibility and pilot scope before it can request inference. The standalone C7 pilot runs separately on synthetic inputs.

```mermaid
flowchart TB
  subgraph TA["Track A · Ingestion and infrastructure"]
    WH["POST /webhooks/github<br/>HMAC-SHA256 over the raw bytes"]
    DUP{"delivery already<br/>claimed?"}
    LOG["GitHub Actions run log"]
    S3[("S3 · private, encrypted")]
    CLEAN["error window, noise stripped<br/>worker copy capped at 8 KiB"]
  end
  subgraph TB2["Track B · Classification"]
    CLF["TF-IDF + LightGBM<br/>ten trained classes to six"]
    GATE{"eligible?<br/>confidence ≥ 0.75"}
  end
  subgraph TC["Track C · Agent and safety"]
    POL{"pilot policy<br/>supports this log?"}
    AG["bounded Bedrock loop<br/>pinned reads · 6 calls · 45 s"]
    VAL["deterministic validation"]
  end
  subgraph TD["Track D · Observability, replay and delivery"]
    LED[("incident ledger")]
    API["GET /api/v1/* · Streamlit dashboard"]
    CW["CloudWatch metrics"]
  end
  STOP(["no further work · 200"])
  HUMAN(["handoff to a maintainer"])
  DRAFT(["reviewed draft preview"])

  WH --> DUP
  DUP -->|yes| STOP
  DUP -->|"no · 202 accepted"| LOG
  LOG --> S3
  LOG --> CLEAN --> CLF --> GATE
  GATE -->|no| HUMAN
  GATE -->|yes| POL
  POL -->|"no · nothing spent"| HUMAN
  POL -->|yes| AG --> VAL
  VAL --> DRAFT
  VAL --> HUMAN
  CLEAN -.-> LED
  GATE -.-> LED
  AG -.->|emit_step| LED
  VAL -.-> LED
  HUMAN -.-> LED
  LED --> API
  LED -.->|off-path| CW
```

No auto-merge, deployment or dispatch authorization: the furthest the agent reaches is a draft a maintainer still has to accept.

## Run the offline worker

From the repository root with Python 3.12 and the project dependencies including the observability extra, run `python -m deploybrain.offline` with `src` on `PYTHONPATH`. No credentials, server, Docker or network are needed. The runner generates an ephemeral signing secret and posts to the shared webhook in process.

For a fresh PowerShell environment, these commands use only an installed interpreter and packages already in the local uv cache. A machine with an empty cache needs the dependencies provisioned first. The dev and dashboard extras support the full test suite.

```powershell
$venv = Join-Path $env:TEMP "deploybrain-c6-$([guid]::NewGuid())"
$python = Join-Path $venv "Scripts/python.exe"
uv venv --offline --python 3.12 $venv
uv pip install --offline --python $python -r pyproject.toml --extra observability --extra dev --extra dashboard
$env:PYTHONPATH = "$PWD/src"
& $python -m deploybrain.offline
& $python -m deploybrain.offline --case preview
& $python -m pytest -q tests/offline
```

The first run writes five JSON summaries and a dedicated SQLite file, `c6-offline.db`. The second command reports `duplicate: true` and the original counts. Supply `--database another-c6.db` to start fresh or `--case unread` to run a single case. Use the case names below.

| Case | Scripted requests | Successful reads | Events | Persisted result |
|---|---:|---:|---:|---|
| `preview` | 3 | 2 | 12 | `preview_ready / preview_only`, E1–E3, V1–V9 pass, CI unknown |
| `unread` | 2 | 1 | 5 | `needs_review / policy_rejected`, E1–E2, V3 fails, V4–V9 skipped |
| `closed` | 0 | 0 | 0 | `needs_review / review_closed` at the simulated cutoff |
| `low` | 0 | 0 | 0 | `needs_review / low_confidence`, about 0.729 against 0.75 |
| `unsupported` | 3 | 2 | 12 | `needs_review / policy_rejected`, V9 fails on a broader pytest log |

The [worker](src/deploybrain/offline/worker.py) checks the repository, run, attempt and failing SHA against its [fixture](src/deploybrain/offline/fixtures.py). The cleaner processes raw fixture text and the checked-in classifier scores the original error window. The clock, provider replies, token counts and Git objects are synthetic. The real pinned reader and validator share one fresh session. Only a passing preview retains a comparison and candidate digest. No candidate executes.

The `offline` namespace ignores environment pricing, CloudWatch and the live database URL. A SQLite transaction commits the supplied delivery ID, exact body digest, incident, route, safe steps, outcome and telemetry together. A conflicting reuse returns 409. Different deliveries of one attempt share the result. A failed database write rolls back for redelivery. The [integration tests](tests/offline/test_worker.py) cover races, restart, faults and bounded provider retries.

This synchronous transaction is specific to local fixtures. The normal ingestion service can now hand off a routed incident or investigate it when the repository, evidence, model and budget meet its requirements. Live attempt-specific log retrieval, durable job leases, independent CI and live provider qualification remain open. There is no publication path in this worker.

### Check S3 locally without an AWS account

The optional integration test archives a synthetic failure with the ingestion service, retrieves it through the replay service, verifies the digest and route, then deletes its temporary object and bucket. It accepts only a loopback port and uses test credentials. With Docker running and the Python environment above, start a disposable LocalStack instance in PowerShell.

```powershell
$previousPort = $env:TEST_LOCALSTACK_PORT
$container = docker run --rm -d -e SERVICES=s3 -e DISABLE_EVENTS=1 -e SKIP_SSL_CERT_DOWNLOAD=1 -p 127.0.0.1::4566 localstack/localstack:3
if ($LASTEXITCODE -ne 0) { throw 'LocalStack failed to start' }
try {
    $env:TEST_LOCALSTACK_PORT = (docker port $container 4566/tcp).Split(':')[-1]
    # Wait for LocalStack to finish starting before the archive request.
    foreach ($attempt in 1..30) {
        if (docker logs $container 2>&1 | Select-String '^Ready\.') { break }
        Start-Sleep -Seconds 1
    }
    & $python -m pytest -q tests/observability/test_replay.py -k localstack
} finally {
    $env:TEST_LOCALSTACK_PORT = $previousPort
    docker stop $container
}
```

This checks the local S3 archive and replay path only. It makes no Bedrock request.

## Run the synthetic Bedrock pilot

Follow the [AWS setup guide](docs/track-c/aws-bedrock-setup.md) first. Use the same Python 3.12 environment, observability extra and `PYTHONPATH` as the offline worker. The preflight uses local files only and needs no AWS profile or budget.

```powershell
python -m deploybrain.bedrock preflight
```

Only after account, privacy and spending approval, set `AWS_PROFILE` for your approved identity and set **both** `DEPLOYBRAIN_BEDROCK_RUN_NANOS` and `DEPLOYBRAIN_BEDROCK_DAY_NANOS` to approved positive integer USD nanodollars (1 USD = 1,000,000,000). Each command below authorizes a separate paid operation. Check for `qualified` before running the second.

```powershell
python -m deploybrain.bedrock qualify --authorize-live
python -m deploybrain.bedrock investigate --authorize-live
```

| Command | Maximum Converse requests | Output tokens per request | Reservation in USD nanodollars |
|---|---:|---:|---:|
| qualify | 2 | 128 | 1,501,440 |
| investigate | 3 | 1,024 | 2,897,280 |

The dedicated local ledger is `~/.deploybrain/c7-bedrock.sqlite3`. Use the same local user, AWS profile and UTC day for both commands. The only runtime action is [bedrock:InvokeModel](https://docs.aws.amazon.com/boto3/latest/reference/services/bedrock-runtime/client/converse.html) on the in-region model `amazon.nova-lite-v1:0` in `us-east-1` and the account's default project. No streaming, CountTokens, GitHub access or publication.

- **Preflight** checks the synthetic source and classifier digests, route, pinned reads and local SDK schemas. It creates no AWS client or ledger.
- **Qualification** requires one `read_code` tool request and a clean end turn echoing a fresh synthetic code from its correlated result. The latest qualification must succeed for the selected profile, target and prompt version that UTC day. The local profile check cannot verify the AWS account. Confirm the active identity separately as described in the guide.
- **Investigation** uses the C6 pilot with a real clock, C4 provider, synthetic Git objects and same-session V1–V9 checks. A valid proposal yields `preview_ready` with a safe diff and CI unknown. A refusal yields `needs_review`. No webhook, offline delivery, dashboard or replay triggers this command. Each invocation is separate and can incur charges.

The [budget ledger](src/deploybrain/bedrock/budget.py) commits the entire reservation before client creation and admits one active command. The worker has 45 seconds including SDK setup, with one SDK attempt per request. The [Nova adapter](src/deploybrain/bedrock/nova.py) limits serialized requests to 4,096 ASCII bytes and reserves 12,000 input tokens each. This is a conservative allowance for fixed fixtures, without an exact tokenizer. It uses the [regional price list](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonBedrock/current/us-east-1/index.json) checked 19 December 2026 at 60 input and 240 output USD nanodollars per token. Confirm pricing before use.

Complete standard uncached usage releases unused funds. Unknown cost keeps the full debit. An unsettled command or observed token overrun locks new work for that UTC day. Protect the ledger and reconcile charges before retrying. These limits apply only to this local ledger. Run `python -m pytest -q tests/bedrock` for [offline SDK and safety tests](tests/bedrock/).

## Run the offline investigation tests

From the repository root with the environment above, run `& $python -m pytest -q`. To run just the [paired unread challenge and control](tests/policy/test_validation.py), use `& $python -m pytest -q tests/policy -k t23`. The [fixtures](tests/agent/fakes.py) use synthetic logs and source, a simulated clock, scripted replies and an in-memory recorder. There is no writer.

| Scripted case | Requests | Reads | Result at the worker boundary |
|---|---:|---:|---|
| 17:30 IST, log path absent | 3 | 2 | `preview_ready / preview_only` · E1, E2 and E3, all nine checks pass, CI unknown |
| Same target, file read skipped | 2 | 1 | `needs_review / policy_rejected` · E1 and E2, V3 fails, V4–V9 skipped |
| 17:45 IST review cutoff | 0 | 0 | `review_closed` |
| ML fixture at 0.74 with a 0.75 threshold | 0 | 0 | `low_confidence` |

Requests count scripted provider calls. Reads count successful investigation tools. Both eligible cases submit the same replacement once. Each starts a fresh [session](src/deploybrain/agent/ports.py).

### Offline Bedrock Converse

Run `python -m pytest -q tests/agent/test_bedrock_review.py` for the same cases through the [Converse adapter](src/deploybrain/agent/bedrock.py), pinned object reader and validator. The [client double](tests/agent/bedrock_fakes.py) returns invented responses and usage. The tests need no AWS SDK, credentials or network. For an optional [SDK shape check](tests/agent/check_converse_shapes.py) with Botocore already cached by uv, run `uv run --offline --no-project --with botocore==1.42.97 python -I tests/agent/check_converse_shapes.py`. It reads the bundled service definition without creating an AWS client.

The worker supplies a fresh provider for each session with the same scope, clock, lease guard and sensitivity check. The [message translator](src/deploybrain/agent/converse.py) builds the three [Converse tool schemas](https://docs.aws.amazon.com/boto3/latest/reference/services/bedrock-runtime/client/converse.html) from C1 and pairs each accepted read with its original tool ID. Only approved evidence enters history. Assistant prose, SDK metadata and raw errors stay out of events. The first proposal ends inference. Validation still requires the original session receipts.

- Supply an explicit target and region, a local input token upper bound for the entire request and a client factory for the remaining seconds. Require [one SDK attempt](https://boto3.amazonaws.com/v1/documentation/api/latest/guide/retries.html) and positive connect and read timeouts whose sum fits the window. Only a transport explicitly signaling a pre-result `TransientError` can use C1's single charged retry within six requests. The worker drops late results.
- Allocate a [meter](src/deploybrain/agent/meter.py) from the remaining incident and daily allowances. Supply dated uncached rates in billionths of a US dollar per token. Reserve up to 12,000 input and 3,000 output tokens per call within 48,000 input and 6,000 output per incident. Missing or unsupported usage keeps the full reservation and leaves estimated cost unknown. A local denial can consume a guard ordinal before dispatch. Count actual attempts from `meter.measurements`, which also includes late responses.
- An outage, timeout or service denial produces `provider_unavailable`. Local limit failures produce `budget_exhausted`. Malformed or truncated tool output produces `tool_denied`. A clean end without a proposal produces `no_proposal`. Only a proposal enters candidate review, where an unread target produces `policy_rejected`.

The adapter has no default client. The [standalone pilot](#run-the-synthetic-bedrock-pilot) requires explicit authorization and a local spending reservation. The [webhook service](src/deploybrain/ingestion/investigation.py) has a separate client and per-incident allowance. C7 qualification and daily spending limits do not apply to webhook traffic. Keep the webhook model configuration unset during standalone testing. Synthetic results establish no model quality, latency or AWS charges.

### Candidate review

The worker calls [`investigate(input, ports)`](src/deploybrain/agent/loop.py) inside `with ports.session:`. A `Handoff` ends the investigation. For a `Candidate`, pass the same object and ports directly to [`validate(candidate, ports, policy=policy, current_head_sha=head)`](src/deploybrain/policy/validation.py) before leaving the session. Supply [`AllocationPolicy(repository_id, repo)`](src/deploybrain/policy/allocation.py) from trusted configuration and the worker's current base observation. The offline fixture simulates both. Validation consumes the proposal once and closes the session. Keep the raw candidate in memory only.

1. V1–V4 check ownership, the exact allowed path, the original file receipt and overlap with the verified parent change. V3 rechecks only the trees pinned by E3. An unread target stops before any lookup with “The target was never read in this investigation.”
2. V5–V7 check both file versions, ignore comment-only or formatting-only edits and count lines from a local unified diff with one context line. At most 20 added plus removed lines, 25% of the original lines and two hunks are allowed. The control costs 2 of 8 lines.
3. V8–V9 parse Python without executing it, check the parent comparison, verify the exact-stock diagnostic and recheck display clearance, base, lease and time. The pilot accepts only a single operator restoration in the final return of `can_allocate(requested, available)` at `src/dispatch/allocation.py`. The result must match the verified parent file byte for byte. Other diagnostic formats and edit families require separate review.

Only the worker advances state. Map `preview_only` to `preview_ready` and other reasons to `needs_review`. Render the returned [Validation](src/deploybrain/contracts.py) as escaped text. It includes all nine ordered results. The event sink receives safe summaries for attempted checks while authority holds. A refusal withholds the diff, counts and digest. A preview supplies the local diff, line counts and SHA-256 of the replacement bytes. CI remains unknown. A maintainer still needs to run unchanged checks for 11/12, 12/12, 13/12 and 1/0.

The shared types, event sink and proposed read boundary await producer and consumer review. See [contributions and test evidence](CONTRIBUTIONS.md).

### Offline publication simulation

Run `python -m pytest -q tests/publication`. Only the [test doubles](tests/publication/doubles.py) implement the writer, repository observations and intent store. The harness uses a synthetic ML route, invented approvals, the C4 Converse double and a simulated clock. No service client, live profile, credentials or configuration are needed. No candidate code runs.

In a fresh test session call [`simulate`](src/deploybrain/publication/simulation.py) directly on the executor's candidate and ports. It consumes the proposal through Gate A and returns the original `Validation` plus a separate synthetic `Outcome`. Calling `validate` first ends the session. A stored preview cannot enter the simulation. [Gate B](src/deploybrain/publication/gate.py) checks the ordered results, digest, scoped target, ML route, provider and explicit trial conditions. Missing approvals, rules, replay, preview, a live profile or a refusal never construct a writer.

1. Reserve the repository ID, base branch and failing SHA once across attempts. Preserve the intent after any interruption. Check the current failed attempt, base, conflicting refs and PRs in every state, kill switch, lease and time before each effect. The simulation keeps the original investigation time limit as well as the job deadline and review cutoff.
2. Prepare one blob, tree and single-parent commit. Check the complete comparison against the original tree, path, mode and both blobs. Create a new ref only, verify its head and request a draft from a fixed template. Read back the exact repository, PR number when known, open draft state, head, base and candidate digest.
3. After interruption use [`reconcile(intent, reader, clock)`](src/deploybrain/publication/recovery.py) with the stored intent. It permits one read with an independent 60-second budget and cannot issue writes. Keep observed identifiers for manual inspection. A null reason means the simulation verified its fixture. A warning can accompany a recovered observation if authority expired in flight. CI remains unknown.

| Synthetic observation | Worker handoff |
|---|---|
| `preview_only` or `policy_rejected` | Show the safe preview or the first failed check. No writer. |
| `duplicate_publication` | Inspect the existing intent or conflicting artifacts. Never retry the mutation. |
| `stale_base`, `stale_attempt`, `session_lost` or `review_closed` | Stop new effects. Surface any observed branch or draft and the reason. Use the coordinator fallback at cutoff. |
| `publication_unknown` | Inspect the exact ref and all matching PRs manually, including closed ones. Preserve orphan evidence. |
| Verified synthetic draft | Label as simulated. Show CI unknown. No actual draft or repair claim. |

A and D still need to review the [ports](src/deploybrain/publication/ports.py), enforce I/O deadlines, supply authoritative observations and persist fenced transitions, intent history and verification under worker ownership. The test ledger uses a process-local lock. Live publication also requires separate authorization, signed input, archive verification, qualified ML and Bedrock, an isolated secret-free installation, reviewed triggers and grants, draft support and durable recovery. Independent checks must run against the candidate commit before claiming a repair.

### Pinned evidence handoff

Inject [GitHubSource](src/deploybrain/agent/github.py) as the source port. Track A must provide a `ReadTransport` bound to the verified installation, repository, attempt, incident, session, failing SHA and path, plus a sensitivity check that explicitly approves unchanged text. Only [offline doubles](tests/agent/git_fakes.py) exist here. Local marker checks alone cannot establish that live data is safe.

The proposed transport accepts an object kind, full SHA and remaining seconds. Enforce time and response-size limits during I/O. Return the original scope, actual object ID and an explicit completeness flag with [commit metadata and file hunks](https://docs.github.com/en/rest/commits/commits#get-a-commit), [nonrecursive trees](https://docs.github.com/en/rest/git/trees#get-a-tree) or [decoded blob bytes](https://docs.github.com/en/rest/git/blobs#get-a-blob). Refuse partial pages, truncation, redaction and unavailable objects. Never retry against a branch. The reader rechecks time and lease between calls.

- **E2** requires one parent and one modified allowed file. The reader verifies both trees, [applies the exact hunks](src/deploybrain/agent/patch.py) to the parent bytes and checks the reconstructed size and [Git blob ID](https://git-scm.com/book/en/v2/Git-Internals-Git-Objects) against the failing tree. This does not issue E3.
- **E3** requires an explicit file read. Every directory must resolve uniquely to a tree and the final entry to a `100644` blob. The reader verifies the byte count and Git ID. The private receipt retains the exact UTF-8 text, mode, scoped path, root tree ID, blob ID and SHA-256 digest. Either read can come first. Both receipts must identify the same head blob.

The reader accepts SHA-1 repositories, ASCII Python paths under `src/` up to 255 characters and six nested directories, and safe nonblank UTF-8 text up to 8 KiB per file and rendered patch. Diff verification requires LF-terminated versions. Multi-file commits, renames and unsupported evidence stop the investigation. For the sample path, a successful diff uses nine transport reads including the parent blob. An explicit file read uses five more including the head blob. V3 adds three tree reads for that existing receipt. Validation never requests a missing commit patch or blob.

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

## Track D · Observability, Replay and Delivery

Track D adds a SQLAlchemy Core ledger (`src/deploybrain/observability/`), a fail-closed `LedgerEvents` sink, a token-protected read-only FastAPI router (`/api/v1/*`), a five-page Streamlit dashboard (`dashboard/`), CloudWatch metric publishing, deterministic offline bundle replay, and S3 recorded-input re-analysis.

```mermaid
flowchart LR
  GH["GitHub Webhook + Logs (Track A)"] --> S3["S3 Archive (Track A)"]
  GH --> CL["Classifier + Route (Track B)"]
  CL --> AG["Bounded Bedrock Agent + V1-V9 (Track C)"]
  AG -->|emit_step / Validation / Handoff| DB["SQLite/PostgreSQL Ledger + Replay (Track D)"]
  DB --> API["GET /api/v1/* + Streamlit Dashboard (Track D)"]
  DB -->|off-path| CW["CloudWatch Metrics (Track D)"]
```

### Run locally

```powershell
# Initialize the SQLite ledger and seed 4 scripted pilot outcomes (namespace: replay)
python -m deploybrain.observability.store --init --seed-demo

# Launch the Streamlit dashboard
streamlit run dashboard/app.py

# Replay a sealed offline bundle (no network or AWS credentials required)
python -m deploybrain.observability.replay pilot-preview

# Print deterministic Markdown results from the ledger
python -m deploybrain.observability.report
```

### Measured Track D budgets (SQLite WAL, offline)

- `LedgerEvents.emit_step` (`n = 500` across 5 incidents): `p95 = 1.47 ms` (budget `≤ 10 ms`), `p99 = 1.64 ms` (budget `≤ 25 ms`).
- `events_after(id, cursor=9990)` over `10,000` events (`n = 25`): `p95 = 0.37 ms` (budget `≤ 20 ms`).
- `list_incidents(limit=200)` over `1,000` rows: `3.98 ms` (budget `≤ 100 ms`).
- `AppTest` render of `1_Incidents.py` with `500` rows: `0.325 s` (budget `≤ 1.500 s`).
- Offline `pilot-preview` bundle replay: `0.043 s` (budget `≤ 5.000 s`); `3/3` identical event, check, and outcome sequences.
- Track D ledger overhead vs. `MemoryEvents` (`5` runs): `15.94 ms` per incident (`0.027%` of 60 s).
- See [Track D results](docs/track-d/results.md), [write-up draft](docs/track-d/writeup-draft.md), and [demo video script](docs/track-d/video-script.md).
