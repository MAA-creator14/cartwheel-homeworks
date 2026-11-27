"""Homework 9, Part E: build profile/results/frontier.csv (offline).

One row for the Homework 8 final run and one for each Homework 9 run, read
from the saved development records in optimize/results/. A configuration is
dominated when another has an equal or higher score and an equal or lower
cost, and is better on at least one of the two. write_pass_5 and latency are
reported but do not change the status.

    uv run --no-sync python profile/scripts/build_frontier.py
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / "optimize" / "results"
OUT = ROOT / "profile" / "results" / "frontier.csv"

RECORDS = [
    "development-final-glm-5.2-20261117-153747.json",         # HW8 final
    "development-fewer-tokens-glm-5.2-20261124-201750.json",  # HW9 Part B (reverted)
    "development-cache-before-gpt-4o-mini-20261126-062559.json",  # HW9 Part C
    "development-cache-after-gpt-4o-mini-20261126-063641.json",   # HW9 Part C (kept)
]

COLUMNS = [
    "candidate", "model", "development_score", "write_pass_5",
    "cost_per_100_conversations_usd", "median_latency_seconds", "frontier_status",
]


def dominates(a: dict, b: dict) -> bool:
    """True when a dominates b."""
    score_ok = a["development_score"] >= b["development_score"]
    cost_ok = a["cost_per_100_conversations_usd"] <= b["cost_per_100_conversations_usd"]
    strictly = (a["development_score"] > b["development_score"]
                or a["cost_per_100_conversations_usd"] < b["cost_per_100_conversations_usd"])
    return score_ok and cost_ok and strictly


def main() -> None:
    rows = []
    for name in RECORDS:
        d = json.loads((RUNS / name).read_text("utf-8"))
        rows.append({
            "candidate": d["candidate"],
            "model": d["model"],
            "development_score": d["score"],
            "write_pass_5": d["write_pass_5"],
            "cost_per_100_conversations_usd": d["cost_per_100_conversations_usd"],
            "median_latency_seconds": d["median_latency_seconds"],
        })

    for row in rows:
        by = [o["candidate"] for o in rows if o is not row and dominates(o, row)]
        row["frontier_status"] = "dominated" if by else "frontier"
        row["_by"] = by

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)

    for r in rows:
        note = f" (by {', '.join(r['_by'])})" if r["_by"] else ""
        print(f"{r['candidate']:13} {r['model']:12} score {r['development_score']:.4f}  "
              f"wp5 {r['write_pass_5']}  ${r['cost_per_100_conversations_usd']:.4f}/100  "
              f"{r['median_latency_seconds']:.2f}s  {r['frontier_status']}{note}")
    print(f"wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
