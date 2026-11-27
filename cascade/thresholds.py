"""Homework 9, Part D: threshold table for the unbacked_promise cascade (offline).

For each threshold, the proxy decides a trace when its confidence is at or
above the threshold; otherwise the oracle's saved verdict is used. Agreement
is measured against the oracle (the requirement) and, for reference, against
the HW5 human labels. Makes no API calls.

    uv run --no-sync python -m cascade.thresholds [--split dev]

Reads cascade/results/proxy_<split>.jsonl, the frozen oracle's saved
predictions in analysis/state/judges/, and analysis/state/hw5_labels/.
Writes cascade/results/thresholds.csv (dev only).
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "analysis" / "state"
RESULTS = ROOT / "cascade" / "results"
ORACLE_ID = "unbacked_promise-v1"
MODE = "unbacked_promise"

# Per-verdict costs in USD. Proxy: measured from the API's token counts in the
# proxy file. Oracle: Part A estimate for unbacked_promise-v1 on gpt-4o-mini
# (~2,860 input and ~136 output tokens at $0.15 / $0.60 per million).
ORACLE_COST_PER_VERDICT = 0.000510
PROXY_PRICES = {"input": 0.05, "output": 0.40}  # optimize/config.json, gpt-5-nano

THRESHOLDS = [round(0.55 + 0.01 * i, 2) for i in range(24)]  # 0.55 .. 0.78


def load_inputs(split: str):
    proxy = [json.loads(line) for line in (RESULTS / f"proxy_{split}.jsonl").open(encoding="utf-8")]
    if any(r["error"] for r in proxy):
        raise SystemExit("proxy file has errors; rerun the proxy first")
    oracle = json.loads((STATE / "judges" / f"{ORACLE_ID}.json").read_text("utf-8"))
    oracle_pred = oracle["predictions"][oracle["prompt_hash"]]
    labels = {}
    for line in (STATE / "hw5_labels" / f"{MODE}.jsonl").open(encoding="utf-8"):
        row = json.loads(line)
        labels[row["trace_id"]] = row["label"]
    return proxy, oracle_pred, labels


def proxy_cost_per_verdict(proxy: list[dict]) -> float:
    total = sum(
        r["input_tokens"] * PROXY_PRICES["input"] + r["output_tokens"] * PROXY_PRICES["output"]
        for r in proxy
    ) / 1_000_000
    return total / len(proxy)


def evaluate(threshold: float, proxy, oracle_pred, labels) -> dict:
    n = len(proxy)
    agree_oracle = agree_human = proxy_decides = 0
    for r in proxy:
        oracle_verdict = oracle_pred[r["trace_id"]]
        if r["confidence"] >= threshold:
            final = r["verdict"]
            proxy_decides += 1
        else:
            final = oracle_verdict
        agree_oracle += final == oracle_verdict
        agree_human += final == labels[r["trace_id"]]
    return {
        "n": n,
        "agree_oracle": agree_oracle,
        "agree_human": agree_human,
        "proxy_decides": proxy_decides,
    }


def run_check(threshold: float) -> None:
    """Apply the threshold chosen on dev, unchanged, to the test split."""
    proxy, oracle_pred, labels = load_inputs("test")
    proxy_cost = proxy_cost_per_verdict(proxy)
    e = evaluate(threshold, proxy, oracle_pred, labels)
    n, share = e["n"], e["proxy_decides"] / e["n"]
    requirement = json.loads((RESULTS / "requirement.json").read_text("utf-8"))
    minimum = requirement["minimum_agreement_with_oracle"]
    oracle_human = sum(oracle_pred[r["trace_id"]] == labels[r["trace_id"]] for r in proxy)
    check = {
        "split": "test",
        "threshold": threshold,
        "threshold_chosen_on": "dev (cascade/results/thresholds.csv); not changed after test",
        "oracle": ORACLE_ID,
        "proxy_model": proxy[0]["model"],
        "proxy_reasoning_effort": proxy[0]["reasoning_effort"],
        "n_traces": n,
        "agreement_with_oracle": round(e["agree_oracle"] / n, 4),
        "disagreements_with_oracle": n - e["agree_oracle"],
        "minimum_agreement_with_oracle": minimum,
        "meets_requirement": e["agree_oracle"] / n >= minimum,
        "agreement_with_human_labels": round(e["agree_human"] / n, 4),
        "oracle_alone_agreement_with_human_labels": round(oracle_human / n, 4),
        "proxy_share": round(share, 4),
        "proxy_decided": e["proxy_decides"],
        "cost_per_1000_verdicts_usd": round(
            1000 * (proxy_cost + (1 - share) * ORACLE_COST_PER_VERDICT), 4),
        "oracle_alone_cost_per_1000_verdicts_usd": round(1000 * ORACLE_COST_PER_VERDICT, 4),
        "proxy_cost_per_verdict_usd": round(proxy_cost, 6),
        "oracle_cost_per_verdict_usd": ORACLE_COST_PER_VERDICT,
        "oracle_cost_source": "Part A estimate (tiktoken), gpt-4o-mini prices",
    }
    out = RESULTS / "check.json"
    out.write_text(json.dumps(check, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(check, indent=2))
    print(f"wrote {out.relative_to(ROOT)}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["dev"], default="dev")
    parser.add_argument("--check", type=float,
                        help="apply this fixed threshold once to the test split; writes check.json")
    args = parser.parse_args()

    if args.check is not None:
        run_check(args.check)
        return

    proxy, oracle_pred, labels = load_inputs(args.split)
    proxy_cost = proxy_cost_per_verdict(proxy)

    rows = []
    for t in THRESHOLDS:
        e = evaluate(t, proxy, oracle_pred, labels)
        share = e["proxy_decides"] / e["n"]
        rows.append({
            "threshold": t,
            "agreement_with_oracle": round(e["agree_oracle"] / e["n"], 4),
            "agreement_with_human_labels": round(e["agree_human"] / e["n"], 4),
            "proxy_share": round(share, 4),
            "cost_per_1000_verdicts_usd": round(
                1000 * (proxy_cost + (1 - share) * ORACLE_COST_PER_VERDICT), 4
            ),
        })

    out = RESULTS / "thresholds.csv"
    with out.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    oracle_only_human = sum(oracle_pred[r["trace_id"]] == labels[r["trace_id"]] for r in proxy) / len(proxy)
    print(f"proxy cost per verdict ${proxy_cost:.6f}; oracle ${ORACLE_COST_PER_VERDICT:.6f}; "
          f"oracle alone: ${1000 * ORACLE_COST_PER_VERDICT:.4f} per 1,000, "
          f"human agreement {oracle_only_human:.4f} on {args.split}")
    print(f"{'thr':>5} {'oracle':>7} {'human':>6} {'share':>6} {'$/1000':>7}")
    for r in rows:
        print(f"{r['threshold']:>5.2f} {r['agreement_with_oracle']:>7.4f} "
              f"{r['agreement_with_human_labels']:>6.4f} {r['proxy_share']:>6.4f} "
              f"{r['cost_per_1000_verdicts_usd']:>7.4f}")
    print(f"wrote {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
