# Track D · Write-up Draft

## Observability, Replay, and Delivery

DeployBrain's Track D makes bounded CI failure investigation observable, auditable, and deterministically replayable without weakening Track C's safety boundaries.

### Event Ledger and Fail-Closed Sink

- **SQLAlchemy Core Ledger (`src/deploybrain/observability/schema.py`, `store.py`):** Persists webhook delivery digests (`deliveries`), idempotent attempt-keyed incidents (`incidents`), ordered lifecycle transitions (`transitions`), classifier routes (`routes`), per-incident sequence-numbered trace events (`events`), validation outcomes and V1–V9 checks (`validations`, `checks`), and finalized telemetry (`telemetry`).
- **Safety by schema (R3):** No table or log line stores model thoughts, full prompts, tool payloads, raw source files, or `Candidate.new_content`. `Store.record_validation` and `projections.incident_detail` strip `safe_diff` whenever `validation.reason != "preview_only"`.
- **Fail-closed hot path (`LedgerEvents.emit_step`):** Executes one short transaction per step using `SELECT ... FOR UPDATE` on PostgreSQL and `PRAGMA journal_mode=WAL` on file-backed SQLite (`p95 = 1.47 ms`, `n = 500`, budget `≤ 10 ms`). Storage errors propagate to Track C's loop, which fails closed with `Handoff("session_lost")`.

### Deterministic Offline Replay and S3 Re-Analysis

- **Versioned Bundles (`observability/replay/`):** Four sealed JSON bundles (`pilot-preview`, `unread-target`, `low-confidence`, `review-closed`) carry canonical SHA-256 digests per section. Any tamper raises `BundleDigestMismatch` before creating an incident. Running `pilot-preview` offline with sockets blocked completes in `0.043 s` (budget `≤ 5 s`) and reproduces identical event sequences, check tuples, and terminal outcomes `3/3` times.
- **S3 Recorded-Input Preview (`reanalyze`):** Fetches `logs/{incident_id}.txt` from S3, runs Track A's `extract_error_window` + `build_cleaned_log` and Track B's `build_route`, and records a new `replay`-namespace incident labelled `recorded_input_preview` without invoking Bedrock or any writer.

### Cost, Latency Telemetry, and CloudWatch

- **Honest Accounting (`telemetry.py`):** Computes end-to-end and per-stage latency from `transitions`, distinct request counts from `usage_ordinal`, and exact integer-nanodollar cost via Track C's `Rates`. Missing pricing env vars (`BEDROCK_*`) or any request lacking token counts yield `cost_nanos = None` (`unknown`), never `$0`.
- **Best-Effort CloudWatch (`CloudWatchPublisher`):** Emits one `put_metric_data` call per finalized incident off the hot path with a 3-second read timeout (`0` AWS calls inside `emit_step`). `EstimatedCostUSD` is omitted when cost is unknown.

### Streamlit Dashboard and Escaped Rendering

- **Five-Page UI (`dashboard/`):** Incidents overview, Incident detail (outcome first, `@st.fragment(run_every=1)` live trace capped at 500 events, V1–V9 table with first failure emphasized, safe diff on `preview_only` only), Human triage queue, Telemetry summary, and Replay runner.
- **Zero raw HTML:** Every untrusted string (summary, repo, reason, next action) renders via `st.text`, `st.code`, or `st.dataframe`; `unsafe_allow_html` is absent across `dashboard/` and verified by `tests/observability/test_safety.py`.

### Production Roadmap

- **Database:** Amazon RDS for PostgreSQL with Alembic schema migrations (replacing `create_schema(engine)`).
- **Queueing & Delivery:** SQS-backed worker queue between webhook ingestion and agent execution, plus push-based trace streaming (SSE/WebSockets) replacing 1-second fragment polling.
- **Tracing & Retention:** AWS X-Ray distributed tracing across ingestion, Bedrock, and GitHub reads, configurable S3/ledger retention policies, and outcome feedback tracking merged vs. rejected previews.
