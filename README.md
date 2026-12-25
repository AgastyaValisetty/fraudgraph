# FraudGraph

**Real-Time Payment Fraud Triage with Hybrid GraphRAG, LangGraph & Standalone MCP Server**

FraudGraph investigates suspicious payment transactions by combining **sub-millisecond multi-hop entity graph traversal** (NetworkX) with **unstructured payment-risk policy retrieval** (pgvector / cosine vector store) inside a stateful **LangGraph** workflow backed by a standalone **Model Context Protocol (MCP)** server. Every verdict is gated by a **deterministic citation validator** (zero LLM) that verifies every cited graph edge, entity node, and policy ID against raw tool outputs.

---

## Architecture

```mermaid
flowchart TD
    Client["Client / Eval Runner<br/>POST /triage/{tx_id}"] --> LG["LangGraph Orchestrator<br/>(Typed TriageState)"]
    LG --> GI["Graph Investigator Node"]
    GI -->|MCP stdio / SSE| MCP["Standalone MCP Server<br/>(mcp_server/server.py)"]
    MCP --> NX["NetworkX Directed Multigraph<br/>get_entity_subgraph / find_shared_devices"]
    MCP --> DB["PostgreSQL 16 + pgvector<br/>(or zero-Docker SQLite + numpy)"]
    GI --> PC["Policy Compliance Node"]
    PC -->|retrieve_policy_clauses| MCP
    PC --> ADJ["Triage Adjudicator Node<br/>(Strict Pydantic JSON Verdict)"]
    ADJ --> VAL["Deterministic Citation Validator<br/>(Pure Python — Zero LLM)"]
    VAL -->|"Invalid & retry < 1"| ADJ
    VAL -->|"Valid / max retries"| OUT["Auditable Verdict + Citations"]
```

---

## 3-Way Ablation Benchmark Results

Evaluated via `python -m eval.run_benchmark --limit 25` across **25 stratified labeled cases** (5 per archetype, isolated in `eval_cases` — never exposed to MCP tools or agents) using `nvidia/nemotron-3.5-lightning:free` via OpenRouter. Full raw results live in [`eval/report.md`](eval/report.md) and [`eval/results.json`](eval/results.json).

| Mode | Verdict Acc | Fraud Ring Recall | Ring Precision | Ring F1 | Citation Faithfulness | p50 Latency | p95 Latency | Avg Tokens/Case |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Baseline A (Flat LLM)** | 68.0% | 66.7% | 76.9% | 71.4% | 40.0% | 1,884 ms | 5,654 ms | 521 |
| **Baseline B (Vector RAG Only)** | 44.0% | 6.7% | 100.0% | 12.5% | 100.0% | 2,135 ms | 6,820 ms | 1,307 |
| **Full System (FraudGraph)** | **100.0%** | **100.0%** | **100.0%** | **100.0%** | **100.0%** | 4,365 ms | 14,684 ms | 3,452 |

### Accuracy by Archetype

| Archetype | Ground Truth | Baseline A (Flat LLM) | Baseline B (Vector RAG Only) | Full System (FraudGraph) |
|---|---|---:|---:|---:|
| `benign_clean` | `APPROVE` | 100.0% (5/5) | 100.0% (5/5) | **100.0% (5/5)** |
| `step_up_ambiguous` | `STEP_UP_AUTH` | 40.0% (2/5) | 100.0% (5/5) | **100.0% (5/5)** |
| `shared_device_ring` | `BLOCK` | 100.0% (5/5) | 0.0% (0/5) | **100.0% (5/5)** |
| `chargeback_mule` | `BLOCK` | 100.0% (5/5) | 20.0% (1/5) | **100.0% (5/5)** |
| `velocity_card_test` | `BLOCK` | 0.0% (0/5) | 0.0% (0/5) | **100.0% (5/5)** |

**Key Takeaway:** Flat LLMs hallucinate ungrounded rules (only 40% citation faithfulness), over-block ambiguous `STEP_UP_AUTH` users, and completely miss card-testing velocity bursts (0%). Vector RAG alone fixes policy faithfulness (100%) and `STEP_UP_AUTH` calibration (100%), but without multi-hop graph evidence it hesitates on fraud rings (6.7% recall). Fusing k-hop entity graphs with policy RAG and deterministic validation delivers **100% accuracy, 100% ring recall, and 100% citation faithfulness**.

> **Note:** On the 25-case benchmark, `shared_device_ring` and `chargeback_mule` also have visible surface cues in flat transaction JSON (e.g., `unverified` KYC / `critical` merchant tier); scaling `--limit` and adding harder stealth rings with clean surface fields further highlights the multi-hop graph advantage.

---

## Tech Stack

- **API & Validation:** Python 3.12, FastAPI, Pydantic v2
- **Database & Vector Store:** PostgreSQL 16 + `pgvector` HNSW ([`docker-compose.yml`](docker-compose.yml), [`sql/schema.sql`](sql/schema.sql)), plus automatic zero-Docker SQLite + NumPy cosine fallback (`db/store.py`)
- **Graph Engine:** NetworkX directed multigraph (`mcp_server/graph_engine.py`)
- **Agent Orchestration:** LangGraph (`agent/graph.py`) with typed `TriageState` and retry routing
- **Tool Protocol:** Official Python `mcp` SDK (`mcp_server/server.py`, compatible with both MCP v1 `FastMCP` and v2 `MCPServer`)
- **Embeddings:** `BAAI/bge-small-en-v1.5` via `sentence-transformers` (optional) with deterministic 384-dim feature-hashing fallback (`scripts/index_policies.py`)
- **LLM Inference:** Any OpenAI-compatible endpoint (OpenRouter free tier, vLLM, Qwen, Nemotron)

---

## Repository Layout

```text
fraudgraph/
├── docker-compose.yml          # PostgreSQL 16 + pgvector
├── sql/schema.sql              # Relational + VECTOR(384) + isolated eval_cases
├── data/policies/              # 12 payment risk policy Markdown files (25 stable POL-* rules)
├── db/
│   ├── config.py               # Environment-backed Settings
│   └── store.py                # Dual backend: Postgres+pgvector / SQLite+numpy
├── scripts/
│   ├── load_ieee_cis.py        # Loads Kaggle IEEE-CIS CSVs (or deterministic synthetic baseline)
│   ├── inject_rings.py         # Injects 3 multi-hop fraud ring archetypes + controls
│   └── index_policies.py       # Parses, embeds, and upserts policy rule chunks
├── mcp_server/
│   ├── graph_engine.py         # NetworkX multigraph, k-hop subgraph, shared device & velocity
│   ├── rag_engine.py           # Vector cosine similarity retriever
│   └── server.py               # Standalone MCP server (stdio / sse)
├── agent/
│   ├── state.py                # AdjudicationOutput (Pydantic) + TriageState
│   ├── llm.py                  # OpenAI-compatible client with model fallbacks & token tracking
│   ├── mcp_client.py           # MCP stdio client / fast in-process adapter
│   ├── validator.py            # Deterministic citation checker (pure Python)
│   └── graph.py                # LangGraph StateGraph workflow + retry routing
├── api/main.py                 # FastAPI service (/health, /stats, /graph/{tx_id}, /triage/{tx_id})
├── eval/
│   ├── run_benchmark.py        # 3-way ablation runner -> report.md + results.json
│   ├── report.md               # Latest benchmark report
│   └── results.json            # Full per-case evaluation output
└── tests/                      # Unit tests (graph engine, validator, LangGraph retry loop)
```

---

## Quickstart

### 1. Install & Configure

```bash
uv venv --python 3.12 .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
uv pip install -r requirements.txt
cp .env.example .env        # Add your OPENROUTER_API_KEY (or vLLM endpoint)
```

*(Optional production database)* Start PostgreSQL 16 + `pgvector`:
```bash
docker compose up -d
# Set DATABASE_URL=postgresql://fraudgraph:fraudgraph@localhost:5432/fraudgraph in .env
# Install optional extras: uv pip install "psycopg[binary]" pgvector sentence-transformers
```

### 2. Populate Data & Index Policies

```bash
python -m scripts.load_ieee_cis --n-transactions 2000 --reset
python -m scripts.inject_rings --rings-per-type 20
python -m scripts.index_policies
```
If Kaggle's `train_transaction.csv` and `train_identity.csv` are placed under `data/ieee-cis/`, `load_ieee_cis.py` ingests them automatically; otherwise it generates a deterministic IEEE-CIS-schema baseline.

### 3. Run Tests

```bash
pytest -v
```

### 4. Start the Standalone MCP Server

```bash
python -m mcp_server.server --transport stdio
# or SSE:
python -m mcp_server.server --transport sse
```

Exposes 4 read-only tools (isolated from `eval_cases`):
- `get_entity_subgraph(tx_id, hops=2)`
- `find_shared_devices(user_id, window_hours=72)`
- `get_merchant_velocity(merchant_id, window_hours=24)`
- `retrieve_policy_clauses(query, top_k=4)`

### 5. Run the FastAPI Service

```bash
uvicorn api.main:app --reload
# POST http://localhost:8000/triage/TX_RDEV_000_5
# GET  http://localhost:8000/graph/TX_RDEV_000_5?hops=2
```

### 6. Reproduce the 3-Way Ablation Benchmark

```bash
python -m eval.run_benchmark --limit 25
```

---

## Resume Summary

**FraudGraph — Hybrid GraphRAG & Multi-Agent Risk Triage** (`LangGraph`, `MCP`, `pgvector`, `NetworkX`, `FastAPI`, `Python`)
- Engineered a stateful multi-agent fraud triage pipeline in LangGraph backed by a standalone Python MCP server exposing k-hop entity-subgraph traversal, shared-device ring detection, merchant velocity checks, and vector policy RAG tools.
- Implemented hybrid GraphRAG fusing 2-hop NetworkX transaction/device/IP/merchant subgraphs with 25 rule-ID-indexed payment risk policies, enforced by a deterministic citation validator with automatic retry on ungrounded claims.
- Benchmarked 3 ablations (Flat LLM vs. Vector RAG vs. FraudGraph) across 25 stratified labeled cases on `nvidia/nemotron-3.5-lightning:free`, lifting verdict accuracy from 68.0% / 44.0% to **100.0%**, multi-hop fraud ring recall from 66.7% / 6.7% to **100.0%**, and citation faithfulness from 40.0% to **100.0%** at 4.37s p50 latency.
