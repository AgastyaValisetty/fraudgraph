"""Tool client bridging LangGraph nodes to the FraudGraph MCP server.

Supports two identical modes behind the same interface:
- `inprocess` (default for high-throughput benchmarks & tests): directly invokes
  the same FraudGraphEngine + PolicyRAGEngine instances backing `mcp_server/server.py`.
- `stdio` (`MCP_USE_STDIO_CLIENT=true`): spawns `python -m mcp_server.server` and
  calls tools strictly over the official MCP stdio protocol.
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any, Dict, List

from db.config import get_settings
from db.store import FraudGraphStore
from mcp_server.graph_engine import FraudGraphEngine
from mcp_server.rag_engine import PolicyRAGEngine


class FraudGraphToolClient:
    def __init__(
        self,
        store: FraudGraphStore | None = None,
        graph_engine: FraudGraphEngine | None = None,
        rag_engine: PolicyRAGEngine | None = None,
        use_stdio: bool | None = None,
    ):
        self.store = store or FraudGraphStore()
        self.graph_engine = graph_engine or FraudGraphEngine(self.store)
        self.rag_engine = rag_engine or PolicyRAGEngine(self.store)
        self.use_stdio = (
            get_settings().mcp_use_stdio_client if use_stdio is None else use_stdio
        )

    def _call_stdio(self, tool_name: str, arguments: Dict[str, Any]) -> Any:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        async def _run() -> Any:
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "mcp_server.server", "--transport", "stdio"],
            )
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    result = await session.call_tool(tool_name, arguments=arguments)
                    text = "".join(
                        getattr(c, "text", "") for c in result.content
                    )
                    return json.loads(text) if text else {}

        return asyncio.run(_run())

    def get_entity_subgraph(self, tx_id: str, hops: int = 2) -> Dict[str, Any]:
        if self.use_stdio:
            return self._call_stdio("get_entity_subgraph", {"tx_id": tx_id, "hops": hops})
        return self.graph_engine.get_entity_subgraph(tx_id=tx_id, hops=hops)

    def find_shared_devices(self, user_id: str, window_hours: int = 72) -> Dict[str, Any]:
        if self.use_stdio:
            return self._call_stdio(
                "find_shared_devices", {"user_id": user_id, "window_hours": window_hours}
            )
        return self.graph_engine.find_shared_devices(
            user_id=user_id, window_hours=window_hours
        )

    def get_merchant_velocity(self, merchant_id: str, window_hours: int = 24) -> Dict[str, Any]:
        if self.use_stdio:
            return self._call_stdio(
                "get_merchant_velocity",
                {"merchant_id": merchant_id, "window_hours": window_hours},
            )
        return self.graph_engine.get_merchant_velocity(
            merchant_id=merchant_id, window_hours=window_hours
        )

    def retrieve_policy_clauses(self, query: str, top_k: int = 4) -> List[Dict[str, Any]]:
        if self.use_stdio:
            return self._call_stdio(
                "retrieve_policy_clauses", {"query": query, "top_k": top_k}
            )
        return self.rag_engine.retrieve_policy_clauses(query=query, top_k=top_k)
