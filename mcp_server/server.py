"""Standalone FraudGraph MCP Server using the official Python `mcp` SDK.

Exposes 4 clean, read-only tools over stdio or SSE:
- get_entity_subgraph(tx_id, hops=2)
- find_shared_devices(user_id, window_hours=72)
- get_merchant_velocity(merchant_id, window_hours=24)
- retrieve_policy_clauses(query, top_k=4)

NOTE: eval_cases is NEVER exposed by any tool in this server.

Usage:
    python -m mcp_server.server            # stdio transport
    python -m mcp_server.server --transport sse
"""

from __future__ import annotations

import argparse
from typing import Any, Dict, List

try:
    # mcp >= 2.0
    from mcp.server.mcpserver import MCPServer as _MCPServer
except ImportError:
    # mcp < 2.0
    from mcp.server.fastmcp import FastMCP as _MCPServer  # type: ignore[no-redef]

from db.store import FraudGraphStore
from mcp_server.graph_engine import FraudGraphEngine
from mcp_server.rag_engine import PolicyRAGEngine


mcp = _MCPServer("fraudgraph")

_store: FraudGraphStore | None = None
_graph_engine: FraudGraphEngine | None = None
_rag_engine: PolicyRAGEngine | None = None


def _get_engines() -> tuple[FraudGraphEngine, PolicyRAGEngine]:
    global _store, _graph_engine, _rag_engine
    if _store is None:
        _store = FraudGraphStore()
        _graph_engine = FraudGraphEngine(_store)
        _rag_engine = PolicyRAGEngine(_store)
    return _graph_engine, _rag_engine  # type: ignore[return-value]


@mcp.tool()
def get_entity_subgraph(tx_id: str, hops: int = 2) -> Dict[str, Any]:
    """Extract the local k-hop entity neighborhood and graph metrics for a transaction."""
    graph_engine, _ = _get_engines()
    return graph_engine.get_entity_subgraph(tx_id=tx_id, hops=hops)


@mcp.tool()
def find_shared_devices(user_id: str, window_hours: int = 72) -> Dict[str, Any]:
    """Find other users sharing the same device or IP subnet and flag linked disputes."""
    graph_engine, _ = _get_engines()
    return graph_engine.find_shared_devices(user_id=user_id, window_hours=window_hours)


@mcp.tool()
def get_merchant_velocity(merchant_id: str, window_hours: int = 24) -> Dict[str, Any]:
    """Compute merchant transaction volume, failed/flagged rate, and 30-day dispute ratio."""
    graph_engine, _ = _get_engines()
    return graph_engine.get_merchant_velocity(merchant_id=merchant_id, window_hours=window_hours)


@mcp.tool()
def retrieve_policy_clauses(query: str, top_k: int = 4) -> List[Dict[str, Any]]:
    """Retrieve the most relevant payment risk policy clauses via vector similarity."""
    _, rag_engine = _get_engines()
    return rag_engine.retrieve_policy_clauses(query=query, top_k=top_k)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the FraudGraph MCP server.")
    parser.add_argument("--transport", choices=["stdio", "sse"], default="stdio")
    args = parser.parse_args()
    mcp.run(transport=args.transport)


if __name__ == "__main__":
    main()
