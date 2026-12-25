"""LangGraph multi-agent fraud triage workflow with deterministic citation validation.

Workflow:
    fetch_tx
       │
       ▼
    graph_investigator   (calls MCP graph/SQL tools)
       │
       ▼
    policy_compliance    (builds signal-aware query & calls MCP RAG tool)
       │
       ▼
    adjudicator          (LLM outputs strict JSON matching AdjudicationOutput)
       │
       ▼
    citation_validator   (pure Python check against raw tool outputs)
       │
       ├── invalid & retry_count < 1 ──► adjudicator (with validation_errors)
       └── valid or max retries ────────► END
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

from langgraph.graph import END, StateGraph

from agent.llm import LLMClient
from agent.mcp_client import FraudGraphToolClient
from agent.state import TriageState
from agent.validator import validate_citations
from db.store import FraudGraphStore


ADJUDICATOR_SYSTEM_PROMPT = """You are a senior payment-fraud triage adjudicator.
Evaluate the transaction using ONLY the provided evidence and respond with ONLY a valid JSON object matching this exact schema:
{
  "verdict": "APPROVE" | "STEP_UP_AUTH" | "BLOCK",
  "risk_score": 0.0,
  "cited_edges": ["EXACT edge strings from graph_evidence"],
  "cited_policies": ["EXACT policy_id strings from policy_evidence"],
  "rationale": "Concise 2-3 sentence explanation tying observed evidence to policy clauses."
}

Strict rules:
- Every string in `cited_edges` MUST be copied verbatim from `graph_evidence.subgraph.edges` or `graph_evidence.shared_devices.evidence_edges`. Never invent or alter an edge.
- Every string in `cited_policies` MUST be copied verbatim from `policy_evidence[*].policy_id` (e.g. "POL-RNG-01"). Never invent a policy ID.
- Choose `BLOCK` for multi-hop fraud rings: shared device rings (>=3 users sharing device with prior dispute or same merchant), chargeback mule clusters (shared IP subnet with disputed user at high-risk/high-dispute merchant), or card testing velocity bursts (>=4 txs across >=3 merchants in 10 min with micro amounts <$15).
- Choose `STEP_UP_AUTH` for mild/ambiguous risks (VPN/proxy IP, new/unverified account without dispute linkage, country mismatch, or moderate merchant warning).
- Choose `APPROVE` for clean established accounts with zero disputes in 2-hop subgraph, zero velocity bursts, and low/medium risk merchants.
- Output JSON only. No markdown fences, no extra prose."""


def build_policy_query(tx_summary: Dict[str, Any], graph_evidence: Dict[str, Any]) -> str:
    """Build a focused RAG query from transaction + graph investigation signals."""
    terms: List[str] = []
    sg_metrics = (graph_evidence.get("subgraph") or {}).get("metrics") or {}
    shared = graph_evidence.get("shared_devices") or {}
    merch = graph_evidence.get("merchant_velocity") or {}

    if shared.get("shared_device_user_count", 0) >= 2:
        terms.append("shared device fraud ring multiple users same merchant")
    if shared.get("has_disputed_linked_user"):
        terms.append("chargeback mule account cluster shared ip subnet prior dispute 10.4")
    if sg_metrics.get("prior_disputes_in_subgraph", 0) > 0:
        terms.append("two-hop prior dispute exposure entity neighborhood")
    if sg_metrics.get("card_txs_last_10m", 0) >= 3 or sg_metrics.get("card_micro_txs_10m", 0) >= 2:
        terms.append("card testing velocity burst micro transactions multiple merchants 10 minutes")
    if merch.get("exceeds_network_threshold") or merch.get("risk_tier") in ("high", "critical"):
        terms.append("merchant rolling 30-day dispute ratio risk tier threshold")
    if tx_summary.get("is_proxy_vpn"):
        terms.append("proxy vpn anonymizing network")
    if tx_summary.get("country_mismatch"):
        terms.append("cross-border bin country mismatch")
    if tx_summary.get("account_age_days", 999) < 30 or tx_summary.get("kyc_tier") == "unverified":
        terms.append("new unverified account step-up policy")
    if not terms:
        terms.append("trusted established account approve baseline policy")
    return " | ".join(terms)


def compact_graph_evidence(graph_evidence: Dict[str, Any], max_edges: int = 30) -> Dict[str, Any]:
    """Keep graph evidence compact to minimize tokens while preserving key ring edges."""
    sg = graph_evidence.get("subgraph") or {}
    shared = graph_evidence.get("shared_devices") or {}
    merch = graph_evidence.get("merchant_velocity") or {}

    raw_edges = list(sg.get("edges") or [])
    # Always keep dispute, shared-device, shared-subnet, and IP edges first
    priority = [
        e for e in raw_edges if any(r in e for r in ("DISPUTES", "USED_DEVICE", "SHARED_SUBNET", "CONNECTED_FROM", "ON_DEVICE"))
    ]
    others = [e for e in raw_edges if e not in priority]
    selected_edges = (priority + others)[:max_edges]

    return {
        "subgraph_metrics": sg.get("metrics") or {},
        "subgraph_edges": selected_edges,
        "shared_devices": {
            "shared_device_user_count": shared.get("shared_device_user_count", 0),
            "same_merchant_24h_user_count": shared.get("same_merchant_24h_user_count", 0),
            "shared_subnet_user_count": shared.get("shared_subnet_user_count", 0),
            "avg_device_ring_account_age_days": shared.get("avg_device_ring_account_age_days", 0),
            "has_disputed_linked_user": shared.get("has_disputed_linked_user", False),
            "disputed_linked_users": shared.get("disputed_linked_users", []),
            "evidence_edges": (shared.get("evidence_edges") or [])[:20],
        },
        "merchant_velocity": merch,
    }


def build_triage_graph(
    store: Optional[FraudGraphStore] = None,
    tool_client: Optional[FraudGraphToolClient] = None,
    llm_client: Optional[LLMClient] = None,
):
    store = store or FraudGraphStore()
    tools = tool_client or FraudGraphToolClient(store=store)
    llm = llm_client or LLMClient()

    def fetch_tx_node(state: TriageState) -> Dict[str, Any]:
        tx_summary = store.get_transaction_summary(state["tx_id"])
        if not tx_summary:
            return {"error": f"Transaction {state['tx_id']} not found", "tx_summary": {}}
        return {
            "tx_summary": tx_summary,
            "retry_count": state.get("retry_count", 0),
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "token_usage": 0,
        }

    def graph_investigator_node(state: TriageState) -> Dict[str, Any]:
        tx = state.get("tx_summary") or {}
        if not tx:
            return {"graph_evidence": {}}
        subgraph = tools.get_entity_subgraph(tx["tx_id"], hops=2)
        shared = tools.find_shared_devices(tx["user_id"], window_hours=72)
        merchant = tools.get_merchant_velocity(tx["merchant_id"], window_hours=24)
        return {
            "graph_evidence": {
                "subgraph": subgraph,
                "shared_devices": shared,
                "merchant_velocity": merchant,
            }
        }

    def policy_compliance_node(state: TriageState) -> Dict[str, Any]:
        tx = state.get("tx_summary") or {}
        ge = state.get("graph_evidence") or {}
        query = build_policy_query(tx, ge)
        clauses = tools.retrieve_policy_clauses(query=query, top_k=6)
        return {"policy_query": query, "policy_evidence": clauses}

    def adjudicator_node(state: TriageState) -> Dict[str, Any]:
        tx = state.get("tx_summary") or {}
        ge = compact_graph_evidence(state.get("graph_evidence") or {})
        policies = state.get("policy_evidence") or []
        val_errors = state.get("validation_errors") or []

        payload = {
            "transaction": tx,
            "graph_evidence": ge,
            "policy_evidence": [
                {"policy_id": p["policy_id"], "title": p["title"], "content": p["content"]}
                for p in policies
            ],
        }
        user_prompt = json.dumps(payload, indent=2)
        if val_errors:
            user_prompt += (
                "\n\nPREVIOUS OUTPUT FAILED CITATION VALIDATION. Fix these errors strictly "
                "using ONLY exact edge strings and policy_id strings present above:\n- "
                + "\n- ".join(val_errors)
            )

        parsed, p_tok, c_tok, model_used = llm.generate_adjudication(
            ADJUDICATOR_SYSTEM_PROMPT, user_prompt
        )
        total_p = state.get("prompt_tokens", 0) + p_tok
        total_c = state.get("completion_tokens", 0) + c_tok
        return {
            "adjudication": parsed.model_dump(),
            "prompt_tokens": total_p,
            "completion_tokens": total_c,
            "token_usage": total_p + total_c,
            "model_used": model_used,
            "retry_count": state.get("retry_count", 0) + (1 if val_errors else 0),
        }

    def citation_validator_node(state: TriageState) -> Dict[str, Any]:
        errors = validate_citations(
            adjudication=state.get("adjudication") or {},
            graph_evidence=state.get("graph_evidence") or {},
            policy_evidence=state.get("policy_evidence") or [],
        )
        return {
            "validation_errors": errors,
            "validation_passed": len(errors) == 0,
        }

    def route_after_validation(state: TriageState) -> str:
        if state.get("validation_passed", True):
            return "done"
        if state.get("retry_count", 0) < 1:
            return "retry"
        return "done"

    workflow = StateGraph(TriageState)
    workflow.add_node("fetch_tx", fetch_tx_node)
    workflow.add_node("graph_investigator", graph_investigator_node)
    workflow.add_node("policy_compliance", policy_compliance_node)
    workflow.add_node("adjudicator", adjudicator_node)
    workflow.add_node("citation_validator", citation_validator_node)

    workflow.set_entry_point("fetch_tx")
    workflow.add_edge("fetch_tx", "graph_investigator")
    workflow.add_edge("graph_investigator", "policy_compliance")
    workflow.add_edge("policy_compliance", "adjudicator")
    workflow.add_edge("adjudicator", "citation_validator")
    workflow.add_conditional_edges(
        "citation_validator",
        route_after_validation,
        {"retry": "adjudicator", "done": END},
    )
    return workflow.compile()


def run_triage(tx_id: str, compiled_graph=None) -> Dict[str, Any]:
    graph = compiled_graph or build_triage_graph()
    t0 = time.perf_counter()
    final_state = graph.invoke({"tx_id": tx_id})
    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    final_state["latency_ms"] = latency_ms
    return final_state
