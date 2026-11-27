"""Homework 9, Part D: run the proxy judge for the unbacked_promise cascade.

The proxy gets the same input the oracle (unbacked_promise-v1) saw in
Homework 5: the frozen judge prompt, the same DocETL wrapper text, and the
same normalized trace text. It adds one instruction asking for a confidence
from 0 to 1. Calls go straight through LiteLLM so that token counts,
including hidden reasoning tokens, are the API's own numbers.

    uv run --no-sync python -m cascade.run_proxy --split dev [--limit 1]

Writes cascade/results/proxy_<split>.jsonl (one line per trace). Reads, and
never writes, analysis/state/judges/, analysis/state/splits.json, and the
HW5 trace inputs.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "analysis" / "state"
RESULTS = ROOT / "cascade" / "results"

ORACLE_ID = "unbacked_promise-v1"
MODE = "unbacked_promise"
PROXY_MODEL = "gpt-5-nano"
REASONING_EFFORT = "minimal"

# The wrapper DocETL put around the oracle's prompt (analysis/helpers/scale.py),
# with the one added confidence instruction and a JSON answer format.
WRAPPER = (
    "\n\n--- Trace to evaluate ---\n"
    "{content}\n\n"
    "First write a critique of the trace against the criterion. "
    "Use specific evidence from the provided trace. Then return result "
    "as exactly Pass when the named failure is absent, or Fail when present.\n"
    "Also give confidence: a number from 0 to 1 for how sure you are that "
    "your result is correct.\n"
    'Answer with JSON only: {{"critique": "...", "result": "Pass" or "Fail", '
    '"confidence": 0.0 to 1.0}}'
)

# Structured outputs: the API enforces these three fields, so the verdict can
# no longer go missing. (A first dev run with plain JSON mode lost the
# "result" field on 36 of 69 traces.) The 0-1 range is checked in code.
RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "judge_verdict",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "critique": {"type": "string"},
                "result": {"type": "string", "enum": ["Pass", "Fail"]},
                "confidence": {"type": "number"},
            },
            "required": ["critique", "result", "confidence"],
            "additionalProperties": False,
        },
    },
}


def trace_ids(split: str) -> list[str]:
    splits = json.loads((STATE / "splits.json").read_text("utf-8"))[MODE]
    return [i if isinstance(i, str) else i["trace_id"] for i in splits[split]]


def judge_one(prompt_text: str, trace_id: str, content: str) -> dict:
    import litellm

    started = time.perf_counter()
    response = litellm.completion(
        model=PROXY_MODEL,
        messages=[{"role": "user", "content": prompt_text + WRAPPER.format(content=content)}],
        reasoning_effort=REASONING_EFFORT,
        response_format=RESPONSE_FORMAT,
    )
    latency = time.perf_counter() - started
    usage = response.usage
    out_details = getattr(usage, "completion_tokens_details", None)
    in_details = getattr(usage, "prompt_tokens_details", None)
    raw = response.choices[0].message.content or ""
    record = {
        "trace_id": trace_id,
        "model": PROXY_MODEL,
        "reasoning_effort": REASONING_EFFORT,
        "input_tokens": usage.prompt_tokens,
        "cached_input_tokens": (getattr(in_details, "cached_tokens", 0) or 0) if in_details else 0,
        "output_tokens": usage.completion_tokens,
        "reasoning_tokens": (getattr(out_details, "reasoning_tokens", 0) or 0) if out_details else 0,
        "latency_seconds": round(latency, 3),
        "verdict": None,
        "confidence": None,
        "critique": None,
        "error": None,
    }
    try:
        answer = json.loads(raw)
        result = answer["result"]
        confidence = float(answer["confidence"])
        if result not in ("Pass", "Fail") or not 0 <= confidence <= 1:
            raise ValueError(f"bad result {result!r} or confidence {confidence!r}")
        # Same convention as the HW5 labels and oracle: Pass = 1, Fail = 0.
        record["verdict"] = 1 if result == "Pass" else 0
        record["confidence"] = confidence
        record["critique"] = answer.get("critique")
    except (ValueError, KeyError, TypeError) as exc:
        # Keep the whole answer so a failure can be diagnosed.
        record["error"] = f"{type(exc).__name__}: {exc}; raw={raw!r}"
    return record


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--split", choices=["dev", "test"], required=True)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--ids", help="comma-separated trace ids (smoke test); writes -smoke file")
    args = parser.parse_args()

    from observability.instrument import load_env

    load_env()
    os.environ["CARTWHEEL_JUDGE_TRACE_SOURCE"] = str(STATE / "hw5_trace_inputs.json")
    from analysis.helpers.scale import _trace_text, load_store_traces

    oracle = json.loads((STATE / "judges" / f"{ORACLE_ID}.json").read_text("utf-8"))
    prompt_text = oracle["prompt_text"]
    store = {t["trace_id"]: t for t in load_store_traces()}
    ids = trace_ids(args.split)[: args.limit]
    if args.ids:
        wanted = args.ids.split(",")
        ids = [i for i in trace_ids(args.split) if i in wanted]

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        records = list(
            pool.map(lambda tid: judge_one(prompt_text, tid, _trace_text(tid, store)), ids)
        )

    RESULTS.mkdir(parents=True, exist_ok=True)
    suffix = "-smoke" if args.ids else (f"-limit{args.limit}" if args.limit else "")
    out = RESULTS / f"proxy_{args.split}{suffix}.jsonl"
    with out.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record) + "\n")

    errors = sum(r["error"] is not None for r in records)
    print(f"{len(records)} traces, {errors} errors, "
          f"input {sum(r['input_tokens'] for r in records):,}, "
          f"output {sum(r['output_tokens'] for r in records):,} "
          f"(reasoning {sum(r['reasoning_tokens'] for r in records):,})")
    print(f"wrote {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
