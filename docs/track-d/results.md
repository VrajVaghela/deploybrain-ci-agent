# Track D · Measured Results

Generated on `2026-12-18` (Python `3.12.10`, pytest `9.2.0`) via:

```powershell
python -m deploybrain.observability.store --seed-demo
python -m deploybrain.observability.report --sha 50dec92
```

Verified identical across two consecutive runs on the same SQLite ledger.

## Report Output

```markdown
# Track D · Measured Results

Commit SHA: `50dec92`

## Telemetry Summary

| Namespace | n | E2E p50 | E2E p95 | Mean input tokens | Mean output tokens | Mean cost | Unknown cost |
|---|---:|---:|---:|---:|---:|---:|---:|
| replay | 4 | 4000.0 ms | 6000.0 ms | 555.0 | 61.2 | unknown | 4/4 |
| live | 0 | N/A | N/A | N/A | N/A | unknown | 0/0 |

## Outcomes by Reason

| Namespace | State | Reason | Count |
|---|---|---|---:|
| replay | needs_review | low_confidence | 1 |
| replay | needs_review | policy_rejected | 1 |
| replay | needs_review | review_closed | 1 |
| replay | preview_ready | preview_only | 1 |
```
