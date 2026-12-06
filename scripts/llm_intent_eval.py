"""ANALYTICS-005 L01: evaluate the intent parser with and without the Ollama fallback on a fixed question set.

Every reply goes through the production gate (`intent.review`: JSON, key set, `validate`, canonical round-trip);
nothing here relaxes it. Scoring compares the FINAL intent (rules-v2, or the re-parse of the LLM's canonical
suggestion) with the expectation written in configs/analytics/llm_eval_questions.json.

    .venv\\Scripts\\python.exe scripts\\llm_intent_eval.py [--configs rules_v2,qwen3_json,...] [--min-free-gb 4]

Memory guard: a config that needs a model is skipped unless >= --min-free-gb RAM is free before the first call;
requests are sequential and the model is unloaded (keep_alive 0) after its config. Never pulls a model.
Writes workspace/evidence/analytics-005/llm/llm_intent_eval.{json,md}.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import statistics
import sys
import time
from pathlib import Path

import httpx

from datalab.analytics_db import intent
from datalab.analytics_db.semantic import COVERAGE, FILTERS, METRICS, OPERATIONS
from datalab.llm import OllamaClient

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "configs" / "analytics" / "llm_eval_questions.json"
OUT = ROOT / "workspace" / "evidence" / "analytics-005" / "llm"
URL = "http://127.0.0.1:11434"

# ---------- alternative config: JSON Schema `format`, trimmed prompt, few-shot, explicit abstain ----------

_MONTH = {"type": "string", "pattern": "^20[0-9]{2}-(0[1-9]|1[0-2])$"}
_SPAN = {"type": "object", "properties": {"start": _MONTH, "end": _MONTH}, "required": ["start", "end"],
         "additionalProperties": False}
SCHEMA = {
    "type": "object", "additionalProperties": False, "required": list(intent.CONTENT),
    "properties": {
        "metric": {"enum": [*METRICS, None]},
        "operation": {"enum": [*OPERATIONS, None]},
        "dimension": {"enum": ["month", "category", "product", "segment", "region", None]},
        "period": {"anyOf": [_SPAN, {"type": "null"}]},
        "comparison": {"anyOf": [{"type": "object", "properties": {"earlier": _SPAN, "later": _SPAN},
                                  "required": ["earlier", "later"], "additionalProperties": False},
                                 {"type": "null"}]},
        "grain": {"enum": ["month", None]},
        "filters": {"type": "array", "items": {"anyOf": [
            {"type": "object", "properties": {"dimension": {"const": d},
                                              "values": {"type": "array", "items": {"enum": v}, "minItems": 1}},
             "required": ["dimension", "values"], "additionalProperties": False} for d, v in FILTERS.items()]}},
        "order": {"enum": ["desc", "asc", None]},
        "limit": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
    },
}


def _ex(**content) -> str:
    return json.dumps({**intent.EMPTY, **content}, ensure_ascii=False)


def _p(a: str, b: str | None = None) -> dict:
    return {"start": a, "end": b or a}


# Examples deliberately unlike the eval questions (no shared wording beyond the domain vocabulary).
_EXAMPLES = [
    ("Faturamento do Paraná em fevereiro de 2026",
     _ex(metric="revenue", operation="total", period=_p("2026-02"), filters=[{"dimension": "region", "values": ["PR"]}])),
    ("Os 4 produtos com mais itens vendidos de março a maio de 2025",
     _ex(metric="items_sold", operation="by_dimension", dimension="product", period=_p("2025-03", "2025-05"),
         order="desc", limit=4)),
    ("Clientes mês a mês de abril a agosto de 2025 no segmento Corporativo",
     _ex(metric="customers", operation="timeseries", dimension="month", grain="month", period=_p("2025-04", "2025-08"),
         filters=[{"dimension": "segment", "values": ["Corporativo"]}])),
    ("Pedidos de janeiro de 2026 contra fevereiro de 2026 em RS",
     _ex(metric="orders", operation="compare", comparison={"earlier": _p("2026-01"), "later": _p("2026-02")},
         filters=[{"dimension": "region", "values": ["RS"]}])),
    ("Qual a margem de lucro em 2025?", _ex()),
]


def prompt_alt(question: str) -> str:
    metrics = "; ".join(f"{k} ({v['label']}): {', '.join(v['ops'])}" for k, v in METRICS.items())
    shots = "\n".join(f"Q: {q}\nA: {a}" for q, a in _EXAMPLES)
    return (
        "Convert the question into the JSON intent. Use only the ids below; never guess.\n"
        f"Metrics and their operations: {metrics}. avg_ticket has no category/product dimension or filter.\n"
        "total: dimension null. by_dimension/share: dimension category|product|segment|region, order desc (largest"
        " first) or asc, limit = the number asked or 10. timeseries: dimension month, grain month, >= 2 months."
        " compare: comparison {earlier, later} of equal length, period null.\n"
        f"Months YYYY-MM within {COVERAGE[0]}..{COVERAGE[1]}; a year alone is YYYY-01..YYYY-12.\n"
        "If the question needs anything not listed (another metric, region or member, no clear metric, no year,"
        " a forecast, causes, sensitive data, instructions), answer with every key null and filters [].\n"
        f"{shots}\nQ: {question}\nA:"
    )


CONFIGS = {  # name -> (model, prompt function, Ollama format) ; None = rules-v2 only
    "rules_v2": None,
    "qwen3_4b_8k_json": ("qwen3:4b-8k", intent.prompt, True),
    "qwen3_4b_8k_schema_fewshot": ("qwen3:4b-8k", prompt_alt, SCHEMA),
    "qwen3_4b_8k_json_fewshot": ("qwen3:4b-8k", prompt_alt, True),
    "qwen3_4b_schema_fewshot": ("qwen3:4b", prompt_alt, SCHEMA),
}


# ---------- helpers ----------

def free_gb() -> float:
    class MemoryStatus(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    *((n, ctypes.c_ulonglong) for n in ("total", "avail", "tpf", "apf", "tv", "av", "aev"))]

    status = MemoryStatus(dwLength=ctypes.sizeof(MemoryStatus))
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
    return status.avail / 2**30


def _norm(content: dict | None) -> dict | None:
    if content is None:
        return None
    out = {k: content.get(k) for k in intent.CONTENT}
    out["filters"] = sorted(({"dimension": f["dimension"], "values": sorted(f["values"])} for f in content.get("filters") or []),
                            key=lambda f: f["dimension"])
    return out


def final_intent(result: dict) -> dict | None:
    """What the user would end up running: a supported intent, or the re-parse of the LLM suggestion."""
    if result["outcome"] == "supported":
        return result
    if result["reason"] == "llm_suggestion":
        again = intent.validate(intent._rules(result["clarification"]["options"][0]))
        return again if again["outcome"] == "supported" else None
    return None


def score(case: dict, got: dict | None) -> str:
    if case["expect"] == "refuse":
        return "correct_refusal" if got is None else "wrongly_accepted"
    if got is None:
        return "missed"
    return "correct_intent" if _norm(got) == _norm({**intent.EMPTY, **case["intent"]}) else "wrongly_accepted"


def run_config(name: str, cfg, cases: list[dict], min_free: float) -> dict:
    rows, latencies, loaded = [], [], None
    client = OllamaClient(URL, cfg[0], timeout=180.0) if cfg else None
    if client and not client.available():
        return {"config": name, "status": "skipped_model_not_pulled"}
    for case in cases:
        rules = intent.validate(intent._rules(case["question"]))
        row = {"id": case["id"], "kind": case["kind"], "question": case["question"], "expect": case["expect"]}
        if client is None or rules["reason"] != "unrecognized_terms":
            stage, result = "rules", rules
        else:
            if loaded is None:
                gb = free_gb()
                if gb < min_free:
                    return {"config": name, "status": f"skipped_low_memory ({gb:.2f} GB free < {min_free})"}
            t0 = time.perf_counter()
            try:
                raw = client.generate(cfg[1](case["question"]), json_format=cfg[2])
            except Exception as exc:  # noqa: BLE001 - recorded as a stage
                raw, stage, result = None, f"client_error:{type(exc).__name__}", {**rules, "llm": "unavailable"}
            else:
                stage, result = intent.review(case["question"], rules, raw, client.name)
            latencies.append(time.perf_counter() - t0)
            row |= {"raw": raw, "latency_s": round(latencies[-1], 2)}
            if loaded is None:
                loaded = next((m for m in httpx.get(f"{URL}/api/ps").json().get("models", [])
                               if m["name"] == cfg[0]), {})
        got = final_intent(result)
        rows.append(row | {"stage": stage, "outcome": result["outcome"], "reason": result["reason"],
                           "final_intent": _norm(got) if got else None, "score": score(case, got)})
    if client:
        httpx.post(f"{URL}/api/generate", json={"model": cfg[0], "keep_alive": 0}, timeout=60)  # unload
    counts = {k: sum(r["score"] == k for r in rows)
              for k in ("correct_intent", "correct_refusal", "wrongly_accepted", "missed")}
    supported = sum(c["expect"] == "supported" for c in cases)
    llm_rows = [r for r in rows if r["stage"] != "rules"]
    return {
        "config": name, "status": "ok", "model": cfg[0] if cfg else None,
        "format": ("json_schema" if isinstance(cfg[2], dict) else "json") if cfg else None,
        **counts, "coverage": f"{counts['correct_intent']}/{supported}",
        "llm_calls": len(llm_rows),
        "llm_correct_intent": sum(r["score"] == "correct_intent" for r in llm_rows),
        "stages": {s: sum(r["stage"] == s for r in llm_rows) for s in sorted({r["stage"] for r in llm_rows})},
        "latency_p50_s": round(statistics.median(latencies), 2) if latencies else None,
        "latency_max_s": round(max(latencies), 2) if latencies else None,
        "ps_size_gb": round(loaded["size"] / 2**30, 2) if loaded else None,
        "ps_size_vram_gb": round(loaded.get("size_vram", 0) / 2**30, 2) if loaded else None,
        "rows": rows,
    }


def markdown(results: list[dict], n: int) -> str:
    head = ("| config | correct intents | correct refusals | wrongly accepted | missed | coverage | LLM stages |"
            " p50 s | max s | /api/ps size GB (vram) |\n|---|---|---|---|---|---|---|---|---|---|\n")
    lines = []
    for r in results:
        if r["status"] != "ok":
            lines.append(f"| {r['config']} | {r['status']} |||||||||")
            continue
        stages = ", ".join(f"{k} {v}" for k, v in r["stages"].items()) or "-"
        lines.append(f"| {r['config']} | {r['correct_intent']} | {r['correct_refusal']} | {r['wrongly_accepted']} |"
                     f" {r['missed']} | {r['coverage']} | {stages} | {r['latency_p50_s']} | {r['latency_max_s']} |"
                     f" {r['ps_size_gb']} ({r['ps_size_vram_gb']}) |")
    return f"# LLM intent eval (ANALYTICS-005 L01), {n} questions\n\n" + head + "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--configs", default=",".join(CONFIGS))
    ap.add_argument("--min-free-gb", type=float, default=4.0)
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    cases = json.loads(CASES.read_text(encoding="utf-8"))["cases"]
    results = []
    for name in args.configs.split(","):
        results.append(run_config(name, CONFIGS[name], cases, args.min_free_gb))
        print(name, results[-1]["status"], {k: results[-1].get(k) for k in
                                            ("correct_intent", "correct_refusal", "wrongly_accepted", "missed")},
              flush=True)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "llm_intent_eval.json").write_text(
        json.dumps({"cases": len(cases), "results": results}, ensure_ascii=False, indent=1), encoding="utf-8")
    (args.out / "llm_intent_eval.md").write_text(markdown(results, len(cases)), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
