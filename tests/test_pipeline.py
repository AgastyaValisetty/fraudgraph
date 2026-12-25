"""End-to-end deterministic test of LangGraph workflow + retry on hallucination."""

from __future__ import annotations

from pathlib import Path

from agent.graph import build_triage_graph, run_triage
from agent.mcp_client import FraudGraphToolClient
from agent.state import AdjudicationOutput
from db.config import Settings
from db.store import FraudGraphStore
from mcp_server.graph_engine import FraudGraphEngine
from mcp_server.rag_engine import PolicyRAGEngine
from scripts.index_policies import index_all_policies
from scripts.inject_rings import inject_rings
from scripts.load_ieee_cis import generate_synthetic_baseline


class FakeHallucinatingThenValidLLM:
    """First call hallucinates a fake policy ID; retry succeeds with valid citations."""

    def __init__(self):
        self.calls = 0

    def generate_adjudication(self, system_prompt: str, user_prompt: str, **kwargs):
        self.calls += 1
        if self.calls == 1:
            return (
                AdjudicationOutput(
                    verdict="BLOCK",
                    risk_score=0.92,
                    cited_edges=[],
                    cited_policies=["POL-FAKE-999"],
                    rationale="First draft with hallucinated policy ID.",
                ),
                120,
                40,
                "fake-model",
            )
        import json

        assert "POL-FAKE-999" in user_prompt
        payload_part = user_prompt.split("\n\nPREVIOUS OUTPUT")[0]
        data = json.loads(payload_part)
        valid_pol = data["policy_evidence"][0]["policy_id"]
        valid_edge = data["graph_evidence"]["subgraph_edges"][0]
        return (
            AdjudicationOutput(
                verdict="BLOCK",
                risk_score=0.95,
                cited_edges=[valid_edge],
                cited_policies=[valid_pol],
                rationale="Fixed verdict citing retrieved graph edge and policy rule.",
            ),
            150,
            45,
            "fake-model",
        )


def test_langgraph_retries_once_on_hallucination(tmp_path: Path):
    db_path = tmp_path / "pipeline_test.db"
    settings = Settings(database_url=f"sqlite:///{db_path.as_posix()}")
    store = FraudGraphStore(settings)
    store.init_schema(reset=True)
    generate_synthetic_baseline(store, n_transactions=80, seed=11)
    inject_rings(store, rings_per_type=2, seed=11)
    index_all_policies(store)

    tx_id = [c for c in store.get_eval_cases() if c["ring_type"] == "shared_device_ring"][0]["tx_id"]
    ge = FraudGraphEngine(store)
    rag = PolicyRAGEngine(store)
    tools = FraudGraphToolClient(store=store, graph_engine=ge, rag_engine=rag, use_stdio=False)
    fake_llm = FakeHallucinatingThenValidLLM()

    compiled = build_triage_graph(store=store, tool_client=tools, llm_client=fake_llm)
    res = run_triage(tx_id, compiled_graph=compiled)

    assert fake_llm.calls == 2
    assert res["retry_count"] == 1
    assert res["validation_passed"] is True
    assert res["adjudication"]["verdict"] == "BLOCK"
    assert res["token_usage"] == 355
