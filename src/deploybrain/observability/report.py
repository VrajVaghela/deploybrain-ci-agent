"""Deterministic Markdown summary report: python -m deploybrain.observability.report."""

import argparse
from collections import Counter

from sqlalchemy import select

from .projections import telemetry_summary
from .schema import incidents
from .store import Store


def _fmt_ms(val: float | str) -> str:
    return val if isinstance(val, str) else f"{val:.1f} ms"


def _fmt_cost(nanos: float | int | None) -> str:
    if nanos is None:
        return "unknown"
    return f"${nanos / 1_000_000_000:.6f}"


def generate_report(store: Store, *, sha: str = "unknown") -> str:
    """Render deterministic Markdown metrics and outcome breakdown from the ledger."""
    lines: list[str] = [
        "# Track D · Measured Results",
        "",
        f"Commit SHA: `{sha}`",
        "",
        "## Telemetry Summary",
        "",
        "| Namespace | n | E2E p50 | E2E p95 | Mean input tokens | Mean output tokens | Mean cost | Unknown cost |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for ns in ("replay", "live"):
        s = telemetry_summary(store, namespace=ns)
        lines.append(
            f"| {ns} | {s.n} | {_fmt_ms(s.e2e_p50_ms)} | {_fmt_ms(s.e2e_p95_ms)} | "
            f"{s.mean_input_tokens} | {s.mean_output_tokens} | "
            f"{_fmt_cost(s.mean_cost_nanos)} | {s.unknown_cost_count}/{s.n} |"
        )

    lines.extend(["", "## Outcomes by Reason", "", "| Namespace | State | Reason | Count |", "|---|---|---|---:|"])
    with store.engine.connect() as conn:
        rows = conn.execute(
            select(incidents.c.namespace, incidents.c.state, incidents.c.reason)
        ).all()
    counts = Counter((r.namespace, r.state, r.reason or "none") for r in rows)
    if not counts:
        lines.append("| — | — | — | 0 |")
    else:
        for (ns, state, reason), count in sorted(counts.items()):
            lines.append(f"| {ns} | {state} | {reason} | {count} |")

    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate Track D Markdown results report")
    parser.add_argument("--sha", default="unknown", help="Git commit SHA to stamp on report")
    args = parser.parse_args(argv)
    store = Store.from_env()
    try:
        print(generate_report(store, sha=args.sha))
        return 0
    finally:
        store.engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
