# Track D · Demo Video Script (Segments 0:00–0:25 and 2:10–2:45)

Target total runtime: **under 3:00** (four narrators: D, A, B, C).

---

## Segment 1 · 0:00–0:25 · Track D Opening (`NIKHIL-07-CYBER`)

**On screen:**
- Dashboard `1_Incidents.py` showing the four seeded/replay outcomes (`preview_ready`, `needs_review / policy_rejected`, `needs_review / low_confidence`, `needs_review / review_closed`) with `REPLAY · scripted · simulated clock` and `CI unknown` badges clearly visible.

**Narration:**
> "When a build breaks fifteen minutes before a deadline, you need to know what failed, whether a fix is safe, and when to hand over to a human. DeployBrain shows all three, live. On the Incidents view, every run carries its exact state, classification confidence, and honest labels."

*(Hands off to Track A at 0:25 for webhook + S3 archive.)*

---

## Segment 5 · 2:10–2:45 · Track D Closing (`NIKHIL-07-CYBER`)

**On screen:**
1. `4_Telemetry.py` showing `n`, `e2e p50/p95`, stage latency bar chart, token counts, and `unknown` cost (or measured cost if `BEDROCK_*` rates are configured).
2. AWS CloudWatch console showing `DeployBrain` metrics (`EndToEndLatency`, `StageLatency`, `IncidentOutcome`, `CheckFailed`). *(Show only if live EC2/CloudWatch run was executed.)*
3. `5_Replay.py` → select `pilot-preview` → click **Replay bundle** → click into `2_Incident_detail.py` showing the deterministic trace and `preview_ready` diff.

**Narration:**
> "Every step is persisted and observable. Across our four deterministic pilot bundles, offline replay completes in under fifty milliseconds per run and reproduces identical traces three out of three times, while live runs push latency and outcome metrics to CloudWatch off the hot path. Any failure can be replayed deterministically from its sealed bundle or S3 archive. We treat the model's output as a proposal and verify every check before a human reviews it."
