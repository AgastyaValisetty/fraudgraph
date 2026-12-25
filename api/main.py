"""FastAPI service for real-time FraudGraph triage.

Endpoints:
- GET  /health
- GET  /stats
- GET  /graph/{tx_id}?hops=2
- POST /triage/{tx_id}
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, Dict

from fastapi import FastAPI, HTTPException, Query

from agent.graph import build_triage_graph, run_triage
from agent.llm import LLMClient
from agent.mcp_client import FraudGraphToolClient
from db.store import FraudGraphStore
from mcp_server.graph_engine import FraudGraphEngine
from mcp_server.rag_engine import PolicyRAGEngine


_state: Dict[str, Any] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    store = FraudGraphStore()
    graph_engine = FraudGraphEngine(store)
    rag_engine = PolicyRAGEngine(store)
    tool_client = FraudGraphToolClient(
        store=store, graph_engine=graph_engine, rag_engine=rag_engine
    )
    llm_client = LLMClient()
    compiled = build_triage_graph(
        store=store, tool_client=tool_client, llm_client=llm_client
    )
    _state["store"] = store
    _state["graph_engine"] = graph_engine
    _state["rag_engine"] = rag_engine
    _state["compiled"] = compiled
    yield
    _state.clear()


app = FastAPI(
    title="FraudGraph API",
    description="Real-Time Payment Fraud Triage with Hybrid GraphRAG & Multi-Agent MCP",
    version="0.1.0",
    lifespan=lifespan,
)


@app.get("/health")
def health() -> Dict[str, Any]:
    store: FraudGraphStore = _state["store"]
    ge: FraudGraphEngine = _state["graph_engine"]
    return {
        "status": "ok",
        "backend": "postgres+pgvector" if store.is_postgres else "sqlite+numpy",
        "graph_nodes": ge.G.number_of_nodes(),
        "graph_edges": ge.G.number_of_edges(),
    }


@app.get("/stats")
def stats() -> Dict[str, Any]:
    store: FraudGraphStore = _state["store"]
    ge: FraudGraphEngine = _state["graph_engine"]
    rag: PolicyRAGEngine = _state["rag_engine"]
    return {
        "db_stats": store.get_db_stats(),
        "graph_nodes": ge.G.number_of_nodes(),
        "graph_edges": ge.G.number_of_edges(),
        "embedder_backend": rag.backend,
    }


@app.get("/graph/{tx_id}")
def get_graph(tx_id: str, hops: int = Query(default=2, ge=1, le=3)) -> Dict[str, Any]:
    ge: FraudGraphEngine = _state["graph_engine"]
    sub = ge.get_entity_subgraph(tx_id=tx_id, hops=hops)
    if "error" in sub:
        raise HTTPException(status_code=404, detail=sub["error"])
    return sub


@app.post("/triage/{tx_id}")
def triage_transaction(tx_id: str) -> Dict[str, Any]:
    result = run_triage(tx_id, compiled_graph=_state["compiled"])
    if result.get("error"):
        raise HTTPException(status_code=404, detail=result["error"])
    return {
        "tx_id": result["tx_id"],
        "adjudication": result.get("adjudication"),
        "validation_passed": result.get("validation_passed"),
        "validation_errors": result.get("validation_errors", []),
        "retry_count": result.get("retry_count", 0),
        "token_usage": result.get("token_usage", 0),
        "latency_ms": result.get("latency_ms", 0.0),
        "model_used": result.get("model_used"),
        "policy_query": result.get("policy_query"),
    }
