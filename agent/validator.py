"""Deterministic Citation Validator (Pure Python, Zero LLM).

Verifies that:
1. Every edge or node in `cited_edges` actually exists in `graph_evidence`.
2. Every policy ID in `cited_policies` actually exists in `policy_evidence`.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Set, Tuple


_WS_RE = re.compile(r"\s+")
_POLICY_ID_RE = re.compile(r"POL-[A-Z0-9-]+")


def _normalize_edge(edge: str) -> str:
    return _WS_RE.sub("", str(edge).strip())


def _collect_valid_graph_refs(graph_evidence: Dict[str, Any]) -> Tuple[Set[str], Set[str]]:
    valid_edges: Set[str] = set()
    valid_nodes: Set[str] = set()

    subgraph = graph_evidence.get("subgraph") or {}
    for e in subgraph.get("edges") or []:
        norm = _normalize_edge(e)
        valid_edges.add(norm)
        # Also allow individual endpoint nodes extracted from valid edges
        parts = norm.split("->")
        if len(parts) == 3:
            valid_nodes.add(parts[0])
            valid_nodes.add(parts[2])

    for n in subgraph.get("nodes") or []:
        if isinstance(n, dict) and n.get("id"):
            valid_nodes.add(_normalize_edge(n["id"]))
        elif isinstance(n, str):
            valid_nodes.add(_normalize_edge(n))

    shared = graph_evidence.get("shared_devices") or {}
    for e in shared.get("evidence_edges") or []:
        norm = _normalize_edge(e)
        valid_edges.add(norm)
        parts = norm.split("->")
        if len(parts) == 3:
            valid_nodes.add(parts[0])
            valid_nodes.add(parts[2])

    return valid_edges, valid_nodes


def _collect_valid_policies(policy_evidence: List[Dict[str, Any]]) -> Set[str]:
    valid: Set[str] = set()
    for item in policy_evidence or []:
        pid = str(item.get("policy_id", "")).strip()
        if pid:
            valid.add(pid.upper())
            for m in _POLICY_ID_RE.findall(pid.upper()):
                valid.add(m)
    return valid


def validate_citations(
    adjudication: Dict[str, Any],
    graph_evidence: Dict[str, Any],
    policy_evidence: List[Dict[str, Any]],
) -> List[str]:
    """Return a list of deterministic validation error messages (empty == valid)."""
    errors: List[str] = []
    valid_edges, valid_nodes = _collect_valid_graph_refs(graph_evidence)
    valid_policies = _collect_valid_policies(policy_evidence)

    cited_edges = adjudication.get("cited_edges") or []
    cited_policies = adjudication.get("cited_policies") or []

    for raw_edge in cited_edges:
        norm = _normalize_edge(raw_edge)
        if not norm:
            continue
        if norm in valid_edges or norm in valid_nodes:
            continue
        # Handle reversed undirected citations gracefully? No — strict match prevents hallucinations!
        errors.append(f"Hallucinated or ungrounded graph citation: '{raw_edge}'")

    for raw_pol in cited_policies:
        cleaned = str(raw_pol).strip().strip("[]").upper()
        if not cleaned:
            continue
        if cleaned not in valid_policies:
            errors.append(f"Hallucinated or ungrounded policy citation: '{raw_pol}'")

    return errors
