"""Homework 9, Part A: add up model cost per call site.

Offline: reads saved traces and judge files, makes no model calls.

    uv run --no-sync python profile/scripts/build_costs.py

Writes profile/results/costs.csv with one row per call site.

Sources
- customer_conversation: traces/support_traces.json (HW3 Langfuse export).
  Input tokens are the API-reported counts. Output tokens were not captured
  (0 and empty output on every generation), so they are estimated with
  tiktoken from the assistant text and tool-call arguments in each trace.
- judge (HW5): analysis/state/judges/unbacked_promise-v*.json. No token counts
  were saved. Input is estimated as the DocETL prompt (judge prompt + wrapper +
  trace text from analysis/state/hw5_trace_inputs.json); output as the saved
  critique plus the verdict. DocETL's own system/schema message is not counted.
- judge (HW7): monitoring/output/*/verdicts.json. Only verdicts were saved, so
  each call is estimated at the average HW5 v1 call (same judge, same format).

tiktoken's o200k_base is gpt-4o-mini's tokenizer; for Claude it is an
approximation.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import tiktoken

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "profile" / "results" / "costs.csv"

# USD per 1M tokens. Opus from optimize/config.json (price_date 2026-11-16);
# gpt-4o-mini confirmed by the student against OpenAI's pricing on 2026-11-24.
PRICES = {
    "claude-opus-4-6": (5.00, 25.00),
    "gpt-4o-mini": (0.15, 0.60),
}

# Text DocETL wraps around each judge prompt (analysis/helpers/scale.py).
DOCETL_WRAPPER = (
    "\n\n--- Trace to evaluate ---\n\n\n"
    "First write a critique of the trace against the criterion. "
    "Use specific evidence from the provided trace. Then return result "
    "as exactly Pass when the named failure is absent, or Fail when present."
)
VERDICT_JSON = '{"critique": "", "result": "Pass"}'

ENC = tiktoken.get_encoding("o200k_base")


def tokens(text: str) -> int:
    return len(ENC.encode(text or ""))


def cost(model: str, inp: int, out: int) -> float:
    pin, pout = PRICES[model]
    return (inp * pin + out * pout) / 1_000_000


def output_texts(value) -> list[str]:
    """Every string under a 'content' key in a trace's output messages."""
    found: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "content" and isinstance(item, str):
                found.append(item)
            else:
                found.extend(output_texts(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(output_texts(item))
    return found


def customer_row() -> dict:
    traces = json.loads((ROOT / "traces/support_traces.json").read_text())["traces"]
    calls = inp = out = 0
    models = set()
    for trace in traces:
        for obs in trace["observations"]:
            if obs["type"] == "GENERATION":
                calls += 1
                inp += int((obs.get("usageDetails") or {}).get("input", 0))
                models.add(obs["model"])
            elif obs["type"] == "TOOL":
                out += tokens(json.dumps(obs.get("input") or {}))
        out += sum(tokens(t) for t in output_texts(trace.get("output")))
    assert models == {"anthropic/claude-opus-4-6"}, models
    model = "claude-opus-4-6"
    return {
        "cost_category": "customer_conversation",
        "call_site": "server/app.py:202",
        "purpose": (
            f"Agent replies to HW3 simulated users ({len(traces)} turns). Input tokens "
            "from the API; output tokens ESTIMATED with tiktoken (not captured in traces)"
        ),
        "model": model,
        "calls": calls,
        "input_tokens": inp,
        "output_tokens": out,
        "cost_usd": round(cost(model, inp, out), 4),
    }


def flatten(messages: list[dict]) -> str:
    return "\n".join(f"{m.get('role')}: {m.get('text')}" for m in messages if m.get("text"))


def hw5_rows() -> tuple[dict, tuple[float, float]]:
    inputs = json.loads((ROOT / "analysis/state/hw5_trace_inputs.json").read_text())
    text_by_id = {r["trace_id"]: flatten(r["trace"]) for r in inputs}
    calls = inp = out = 0
    v1 = [0, 0, 0]
    missing = 0
    for version in (0, 1, 2):
        judge = json.loads(
            (ROOT / f"analysis/state/judges/unbacked_promise-v{version}.json").read_text()
        )
        assert judge["model"] == "gpt-4o-mini"
        prompt_tokens = tokens(judge["prompt_text"] + DOCETL_WRAPPER)
        for preds in judge["predictions"].values():
            critiques = next(iter(judge["critiques"].values()), {})
            for trace_id in preds:
                if trace_id not in text_by_id:
                    missing += 1
                    continue
                i = prompt_tokens + tokens(text_by_id[trace_id])
                o = tokens(critiques.get(trace_id, "")) + tokens(VERDICT_JSON)
                calls += 1
                inp += i
                out += o
                if version == 1:
                    v1[0] += 1
                    v1[1] += i
                    v1[2] += o
    if missing:
        print(f"warning: {missing} HW5 predictions had no saved trace text and were skipped")
    model = "gpt-4o-mini"
    row = {
        "cost_category": "judge",
        "call_site": "analysis/helpers/scale.py:259",
        "purpose": (
            "HW5 unbacked_promise judge, v0 dev + v1 dev and test + v2 dev. Input and "
            "output tokens ESTIMATED with tiktoken (judge runs saved no token counts)"
        ),
        "model": model,
        "calls": calls,
        "input_tokens": inp,
        "output_tokens": out,
        "cost_usd": round(cost(model, inp, out), 4),
    }
    return row, (v1[1] / v1[0], v1[2] / v1[0])


def hw7_row(v1_average: tuple[float, float]) -> dict:
    calls = 0
    for period in ("before", "after"):
        data = json.loads((ROOT / f"monitoring/output/{period}/verdicts.json").read_text())
        assert data["judge_id"] == "unbacked_promise-v1"
        calls += len(data["verdicts"])
    inp = round(calls * v1_average[0])
    out = round(calls * v1_average[1])
    model = "gpt-4o-mini"
    return {
        "cost_category": "judge",
        "call_site": "monitoring/run_judges.py:127",
        "purpose": (
            "HW7 monitoring with frozen unbacked_promise-v1, before and after periods. "
            "Tokens ESTIMATED as calls x average HW5 v1 call (only verdicts were saved)"
        ),
        "model": model,
        "calls": calls,
        "input_tokens": inp,
        "output_tokens": out,
        "cost_usd": round(cost(model, inp, out), 4),
    }


def main() -> None:
    hw5, v1_average = hw5_rows()
    rows = [customer_row(), hw5, hw7_row(v1_average)]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    fields = ["cost_category", "call_site", "purpose", "model", "calls",
              "input_tokens", "output_tokens", "cost_usd"]
    with OUT.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    total = sum(r["cost_usd"] for r in rows)
    for r in rows:
        print(f"{r['cost_category']:22} {r['call_site']:32} calls {r['calls']:4}  "
              f"in {r['input_tokens']:>9,}  out {r['output_tokens']:>7,}  "
              f"${r['cost_usd']:.4f}  ({r['cost_usd'] / total:.1%})")
    print(f"wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
