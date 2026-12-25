"""Reproducible 3-way ablation benchmark for FraudGraph.

Modes compared over the exact same labeled cases from `eval_cases`:
- baseline_flat:   Flat tx_summary JSON only (no RAG, no graph)
- baseline_rag:    tx_summary + pgvector/numpy policy RAG (no graph)
- full_fraudgraph: Hybrid GraphRAG + LangGraph + MCP + deterministic citation validator

Outputs:
- eval/results.json
- eval/report.md

Usage:
    python -m eval.run_benchmark --limit 50
"""

from __future__ import annotations

import argparse
import json
import math
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List

from agent.graph import build_triage_graph, run_triage
from agent.llm import LLMClient
from agent.mcp_client import FraudGraphToolClient
from agent.validator import validate_citations
from db.config import PROJECT_ROOT
from db.store import FraudGraphStore
from mcp_server.graph_engine import FraudGraphEngine
from mcp_server.rag_engine import PolicyRAGEngine


FLAT_SYSTEM_PROMPT = """You are a payment-fraud triage analyst.
Respond with ONLY a valid JSON object matching this exact schema:
{
  "verdict": "APPROVE" | "STEP_UP_AUTH" | "BLOCK",
  "risk_score": 0.0,
  "cited_edges": [],
  "cited_policies": [],
  "rationale": "Concise 1-2 sentence explanation."
}
Evaluate strictly from the provided transaction summary JSON. Output JSON only."""

RAG_SYSTEM_PROMPT = """You are a payment-fraud triage analyst.
Respond with ONLY a valid JSON object matching this exact schema:
{
  "verdict": "APPROVE" | "STEP_UP_AUTH" | "BLOCK",
  "risk_score": 0.0,
  "cited_edges": [],
  "cited_policies": ["EXACT policy_id from policy_evidence"],
  "rationale": "Concise 2 sentence explanation citing relevant policy IDs."
}
Evaluate strictly from the provided transaction summary and policy clauses. Do not invent policy IDs. Output JSON only."""

RING_TYPES = {"shared_device_ring", "chargeback_mule", "velocity_card_test"}


def percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(s[int(k)], 2)
    return round(s[f] * (c - k) + s[c] * (k - f), 2)


def compute_metrics(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(records)
    if n == 0:
        return {}
    correct = sum(1 for r in records if r["predicted"] == r["ground_truth"])
    faithful = sum(1 for r in records if r["validation_passed"])
    latencies = [r["latency_ms"] for r in records]
    tokens = [r["token_usage"] for r in records]

    # Fraud ring binary metrics: positive = ring_type in RING_TYPES; predicted positive = verdict == BLOCK
    tp = sum(1 for r in records if r["ring_type"] in RING_TYPES and r["predicted"] == "BLOCK")
    fn = sum(1 for r in records if r["ring_type"] in RING_TYPES and r["predicted"] != "BLOCK")
    fp = sum(1 for r in records if r["ring_type"] not in RING_TYPES and r["predicted"] == "BLOCK")

    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0

    # Per ring_type accuracy breakdown
    by_type: Dict[str, Dict[str, Any]] = {}
    for r in records:
        rt = r["ring_type"]
        bucket = by_type.setdefault(rt, {"total": 0, "correct": 0, "blocked": 0})
        bucket["total"] += 1
        if r["predicted"] == r["ground_truth"]:
            bucket["correct"] += 1
        if r["predicted"] == "BLOCK":
            bucket["blocked"] += 1
    for rt, b in by_type.items():
        b["accuracy"] = round(b["correct"] / b["total"], 4)

    return {
        "n_cases": n,
        "verdict_accuracy": round(correct / n, 4),
        "ring_precision": round(precision, 4),
        "ring_recall": round(recall, 4),
        "ring_f1": round(f1, 4),
        "citation_faithfulness": round(faithful / n, 4),
        "latency_p50_ms": percentile(latencies, 50),
        "latency_p95_ms": percentile(latencies, 95),
        "avg_tokens_per_case": round(sum(tokens) / n, 1),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "errors": sum(1 for r in records if r.get("error")),
        "models_used": dict(Counter(r.get("model_used", "unknown") for r in records)),
        "by_ring_type": by_type,
    }


def select_stratified_cases(cases: List[Dict[str, Any]], limit: int) -> List[Dict[str, Any]]:
    """Sample evenly across all 5 ring_type archetypes."""
    if limit >= len(cases):
        return cases
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for c in cases:
        groups.setdefault(c["ring_type"], []).append(c)
    per_group = max(1, limit // len(groups))
    selected: List[Dict[str, Any]] = []
    for key in sorted(groups.keys()):
        selected.extend(groups[key][:per_group])
    return selected[:limit]


def run_benchmark(limit: int = 50, modes: List[str] | None = None, out_dir: Path | None = None) -> Dict[str, Any]:
    modes = modes or ["baseline_flat", "baseline_rag", "full_fraudgraph"]
    out_dir = out_dir or (PROJECT_ROOT / "eval")
    out_dir.mkdir(parents=True, exist_ok=True)

    store = FraudGraphStore()
    all_cases = store.get_eval_cases()
    cases = select_stratified_cases(all_cases, limit)
    print(f"Running benchmark on {len(cases)} stratified eval cases across modes: {modes}")

    ge = FraudGraphEngine(store)
    rag = PolicyRAGEngine(store)
    tools = FraudGraphToolClient(store=store, graph_engine=ge, rag_engine=rag, use_stdio=False)
    llm = LLMClient()
    compiled = build_triage_graph(store=store, tool_client=tools, llm_client=llm)

    all_results: Dict[str, Any] = {
        "n_cases": len(cases),
        "primary_model": llm.settings.llm_model,
        "embedder_backend": rag.backend,
        "modes": {},
        "records": {},
    }

    for mode in modes:
        print(f"\n=== Mode: {mode} ===")
        records: List[Dict[str, Any]] = []
        for idx, case in enumerate(cases, 1):
            tx_id = case["tx_id"]
            gt = case["ground_truth_verdict"]
            ring_type = case["ring_type"]
            t0 = time.perf_counter()
            err = None
            pred = "ERROR"
            p_tok = c_tok = 0
            model_used = "error"
            val_passed = False
            val_errors: List[str] = []

            try:
                if mode == "baseline_flat":
                    tx = store.get_transaction_summary(tx_id) or {}
                    parsed, p_tok, c_tok, model_used = llm.generate_adjudication(
                        FLAT_SYSTEM_PROMPT, json.dumps({"transaction": tx}, indent=2)
                    )
                    pred = parsed.verdict
                    adj = parsed.model_dump()
                    val_errors = validate_citations(adj, {}, [])
                    val_passed = len(val_errors) == 0

                elif mode == "baseline_rag":
                    tx = store.get_transaction_summary(tx_id) or {}
                    q = (
                        f"fraud risk policy mcc {tx.get('mcc')} "
                        f"risk_tier {tx.get('merchant_risk_tier')} "
                        f"amount {tx.get('amount')} "
                        f"{'vpn proxy ' if tx.get('is_proxy_vpn') else ''}"
                        f"{'country mismatch ' if tx.get('country_mismatch') else ''}"
                        f"account age {tx.get('account_age_days')} kyc {tx.get('kyc_tier')}"
                    )
                    policies = tools.retrieve_policy_clauses(q, top_k=4)
                    payload = {
                        "transaction": tx,
                        "policy_evidence": [
                            {"policy_id": p["policy_id"], "title": p["title"], "content": p["content"]}
                            for p in policies
                        ],
                    }
                    parsed, p_tok, c_tok, model_used = llm.generate_adjudication(
                        RAG_SYSTEM_PROMPT, json.dumps(payload, indent=2)
                    )
                    pred = parsed.verdict
                    adj = parsed.model_dump()
                    val_errors = validate_citations(adj, {}, policies)
                    val_passed = len(val_errors) == 0

                elif mode == "full_fraudgraph":
                    res = run_triage(tx_id, compiled_graph=compiled)
                    adj = res.get("adjudication") or {}
                    pred = adj.get("verdict", "ERROR")
                    p_tok = res.get("prompt_tokens", 0)
                    c_tok = res.get("completion_tokens", 0)
                    model_used = res.get("model_used", "unknown")
                    val_passed = bool(res.get("validation_passed", False))
                    val_errors = res.get("validation_errors", [])
                else:
                    raise ValueError(f"Unknown mode: {mode}")
            except Exception as exc:
                err = str(exc)

            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            rec = {
                "tx_id": tx_id,
                "ring_type": ring_type,
                "ground_truth": gt,
                "predicted": pred,
                "validation_passed": val_passed,
                "validation_errors": val_errors,
                "prompt_tokens": p_tok,
                "completion_tokens": c_tok,
                "token_usage": p_tok + c_tok,
                "latency_ms": latency_ms,
                "model_used": model_used,
                "error": err,
            }
            records.append(rec)
            status = "OK" if pred == gt else ("ERR" if err else "MISS")
            print(
                f"  [{idx:02d}/{len(cases)}] {tx_id} ({ring_type}): "
                f"gt={gt} pred={pred} [{status}] faith={val_passed} {latency_ms:.0f}ms ({model_used})"
            )

        metrics = compute_metrics(records)
        all_results["modes"][mode] = metrics
        all_results["records"][mode] = records
        print(
            f"Summary {mode}: acc={metrics['verdict_accuracy']:.1%}, "
            f"ring_recall={metrics['ring_recall']:.1%}, ring_f1={metrics['ring_f1']:.1%}, "
            f"faith={metrics['citation_faithfulness']:.1%}, p50={metrics['latency_p50_ms']}ms, "
            f"avg_tok={metrics['avg_tokens_per_case']}"
        )

    results_path = out_dir / "results.json"
    results_path.write_text(json.dumps(all_results, indent=2), encoding="utf-8")

    report_md = render_markdown_report(all_results)
    report_path = out_dir / "report.md"
    report_path.write_text(report_md, encoding="utf-8")
    print(f"\nSaved {results_path} and {report_path}")
    return all_results


def render_markdown_report(results: Dict[str, Any]) -> str:
    label_map = {
        "baseline_flat": "Baseline A (Flat LLM)",
        "baseline_rag": "Baseline B (Vector RAG Only)",
        "full_fraudgraph": "Full System (FraudGraph)",
    }
    lines = [
        "# FraudGraph 3-Way Ablation Benchmark Report",
        "",
        f"- **Eval Cases:** {results['n_cases']} stratified cases (isolated `eval_cases` table)",
        f"- **Primary LLM:** `{results['primary_model']}` (via OpenRouter API)",
        f"- **Embeddings:** `{results['embedder_backend']}`",
        "",
        "## Headline Comparison",
        "",
        "| Mode | Verdict Acc | Fraud Ring Recall | Ring Precision | Ring F1 | Citation Faithfulness | p50 Latency | p95 Latency | Avg Tokens/Case |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for mode, m in results["modes"].items():
        lines.append(
            f"| {label_map.get(mode, mode)} "
            f"| {m['verdict_accuracy']*100:.1f}% "
            f"| {m['ring_recall']*100:.1f}% "
            f"| {m['ring_precision']*100:.1f}% "
            f"| {m['ring_f1']*100:.1f}% "
            f"| {m['citation_faithfulness']*100:.1f}% "
            f"| {m['latency_p50_ms']:.0f} ms "
            f"| {m['latency_p95_ms']:.0f} ms "
            f"| {m['avg_tokens_per_case']:.0f} |"
        )

    lines.extend(["", "## Accuracy by Archetype", ""])
    archetypes = sorted(
        {rt for m in results["modes"].values() for rt in m.get("by_ring_type", {}).keys()}
    )
    header = "| Archetype | " + " | ".join(label_map.get(k, k) for k in results["modes"].keys()) + " |"
    sep = "|---|" + "|".join("---:" for _ in results["modes"]) + "|"
    lines.extend([header, sep])
    for rt in archetypes:
        vals = []
        for mode, m in results["modes"].items():
            b = m.get("by_ring_type", {}).get(rt)
            vals.append(f"{b['accuracy']*100:.1f}% ({b['correct']}/{b['total']})" if b else "—")
        lines.append(f"| `{rt}` | " + " | ".join(vals) + " |")
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run FraudGraph 3-way ablation benchmark.")
    parser.add_argument("--limit", type=int, default=25, help="Total stratified eval cases.")
    parser.add_argument(
        "--modes",
        nargs="+",
        default=["baseline_flat", "baseline_rag", "full_fraudgraph"],
    )
    args = parser.parse_args()
    run_benchmark(limit=args.limit, modes=args.modes)


if __name__ == "__main__":
    main()
