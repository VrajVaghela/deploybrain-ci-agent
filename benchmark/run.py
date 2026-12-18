"""Score the ingestion and routing pipeline over the planted-bug fixture set.

Thirteen real GitHub Actions failures, one per failure class, each a whole
archived run log. Every case goes through the deployed path — the shared
error window, the classifier, then the gate that Track C actually reads.

    python -m benchmark.run          (from the repository root)
"""

import csv
import sys
from pathlib import Path

from deploybrain.ingestion.classify_route import THRESHOLD, build_route
from deploybrain.ingestion.preprocessing import build_cleaned_log, extract_error_window

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "ingestion" / "fixtures"
LABELS = Path(__file__).parent / "labels.csv"


def score() -> dict:
    results, reductions = [], []
    for row in csv.DictReader(LABELS.open()):
        raw = (FIXTURES / row["file"]).read_text(encoding="utf-8")
        window = extract_error_window(raw)
        log = build_cleaned_log("1", "1", 1, "owner/repo", "a" * 40, raw)
        route = build_route(log, window)
        reductions.append(1 - len(window) / len(raw))
        results.append({
            "case": row["file"].removesuffix(".txt"),
            "planted": row["planted_failure"],
            "intended": row["intended_route"],
            "category": route.category,
            "confidence": route.confidence,
            "route": "AGENT" if route.eligible else "HUMAN",
            "reason": route.reason,
        })

    total = len(results)
    correct = sum(r["route"] == r["intended"] for r in results)
    called = [r for r in results if r["route"] == "AGENT"]
    hits = sum(r["intended"] == "AGENT" for r in called)
    return {
        "results": results,
        "total": total,
        "routing_accuracy": correct / total,
        "agent_precision": hits / len(called) if called else None,
        "agent_coverage": len(called) / total,
        "mean_reduction": sum(reductions) / len(reductions),
    }


def main() -> int:
    report = score()
    header = f"{'case':<9} {'planted failure':<27} {'category':<22} {'conf':>6} {'route':<6} {'intended':<8}"
    print(header)
    print("-" * len(header))
    for row in report["results"]:
        confidence = "-" if row["confidence"] is None else f"{row['confidence']:.3f}"
        flag = "" if row["route"] == row["intended"] else "   <- missed"
        print(
            f"{row['case']:<9} {row['planted']:<27} {row['category']:<22} "
            f"{confidence:>6} {row['route']:<6} {row['intended']:<8}{flag}"
        )
    precision = report["agent_precision"]
    print()
    print(f"cases                 {report['total']}")
    print(f"routing accuracy      {report['routing_accuracy']:.3f}")
    print(f"agent precision       {'N/A' if precision is None else f'{precision:.3f}'}")
    print(f"agent coverage        {report['agent_coverage']:.3f}")
    print(f"mean noise reduction  {report['mean_reduction']:.1%}")
    print(f"eligibility gate      {THRESHOLD} on test_failure and compilation_error")
    return 0


if __name__ == "__main__":
    sys.exit(main())
