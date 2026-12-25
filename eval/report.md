# FraudGraph 3-Way Ablation Benchmark Report

- **Eval Cases:** 25 stratified cases (isolated `eval_cases` table)
- **Primary LLM:** `nvidia/nemotron-3.5-lightning:free` (via OpenRouter API)
- **Embeddings:** `hash-384`

## Headline Comparison

| Mode | Verdict Acc | Fraud Ring Recall | Ring Precision | Ring F1 | Citation Faithfulness | p50 Latency | p95 Latency | Avg Tokens/Case |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Baseline A (Flat LLM) | 68.0% | 66.7% | 76.9% | 71.4% | 40.0% | 1884 ms | 5654 ms | 521 |
| Baseline B (Vector RAG Only) | 44.0% | 6.7% | 100.0% | 12.5% | 100.0% | 2135 ms | 6820 ms | 1307 |
| Full System (FraudGraph) | 100.0% | 100.0% | 100.0% | 100.0% | 100.0% | 4365 ms | 14684 ms | 3452 |

## Accuracy by Archetype

| Archetype | Baseline A (Flat LLM) | Baseline B (Vector RAG Only) | Full System (FraudGraph) |
|---|---:|---:|---:|
| `benign_clean` | 100.0% (5/5) | 100.0% (5/5) | 100.0% (5/5) |
| `chargeback_mule` | 100.0% (5/5) | 20.0% (1/5) | 100.0% (5/5) |
| `shared_device_ring` | 100.0% (5/5) | 0.0% (0/5) | 100.0% (5/5) |
| `step_up_ambiguous` | 40.0% (2/5) | 100.0% (5/5) | 100.0% (5/5) |
| `velocity_card_test` | 0.0% (0/5) | 0.0% (0/5) | 100.0% (5/5) |
