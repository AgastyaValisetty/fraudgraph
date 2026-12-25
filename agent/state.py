"""Pydantic verdict schema and LangGraph TriageState definition."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, TypedDict

from pydantic import BaseModel, Field


VerdictType = Literal["APPROVE", "STEP_UP_AUTH", "BLOCK"]


class AdjudicationOutput(BaseModel):
    """Strict structured JSON schema required from the Triage Adjudicator LLM."""

    verdict: VerdictType = Field(description="Final triage decision.")
    risk_score: float = Field(ge=0.0, le=1.0, description="Calibrated fraud risk score in [0.0, 1.0].")
    cited_edges: List[str] = Field(
        default_factory=list,
        description="Exact edge strings from graph_evidence, e.g. 'U:102->USED_DEVICE->D:55'.",
    )
    cited_policies: List[str] = Field(
        default_factory=list,
        description="Exact policy IDs from policy_evidence, e.g. 'POL-RNG-01'.",
    )
    rationale: str = Field(
        description="Concise 2-3 sentence explanation tying observed graph evidence to cited policy clauses."
    )


class TriageState(TypedDict, total=False):
    """Shared typed state passed through every LangGraph node."""

    tx_id: str
    tx_summary: Dict[str, Any]
    graph_evidence: Dict[str, Any]
    policy_query: str
    policy_evidence: List[Dict[str, Any]]
    adjudication: Dict[str, Any]
    validation_errors: List[str]
    validation_passed: bool
    retry_count: int
    prompt_tokens: int
    completion_tokens: int
    token_usage: int
    latency_ms: float
    model_used: str
    error: str
