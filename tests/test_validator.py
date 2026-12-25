"""Unit tests for the deterministic citation validator."""

from __future__ import annotations

from agent.validator import validate_citations


SAMPLE_GRAPH_EVIDENCE = {
    "subgraph": {
        "nodes": [{"id": "U:101"}, {"id": "D:55"}, {"id": "DSP:9"}, {"id": "TX:401"}],
        "edges": [
            "U:101->USED_DEVICE->D:55",
            "DSP:9->DISPUTES->TX:401",
        ],
    },
    "shared_devices": {
        "evidence_edges": ["U:102->USED_DEVICE->D:55"],
    },
}

SAMPLE_POLICY_EVIDENCE = [
    {"policy_id": "POL-RNG-01", "title": "Shared Device Ring"},
    {"policy_id": "POL-FRD-04", "title": "Prior Dispute Exposure"},
]


def test_valid_citations_pass():
    adj = {
        "verdict": "BLOCK",
        "cited_edges": [
            "U:101->USED_DEVICE->D:55",
            "U:102->USED_DEVICE->D:55",
            "DSP:9->DISPUTES->TX:401",
        ],
        "cited_policies": ["POL-RNG-01", "POL-FRD-04"],
    }
    assert validate_citations(adj, SAMPLE_GRAPH_EVIDENCE, SAMPLE_POLICY_EVIDENCE) == []


def test_hallucinated_edge_caught():
    adj = {
        "verdict": "BLOCK",
        "cited_edges": ["U:999->USED_DEVICE->D:55"],
        "cited_policies": ["POL-RNG-01"],
    }
    errors = validate_citations(adj, SAMPLE_GRAPH_EVIDENCE, SAMPLE_POLICY_EVIDENCE)
    assert len(errors) == 1
    assert "U:999->USED_DEVICE->D:55" in errors[0]


def test_hallucinated_policy_caught():
    adj = {
        "verdict": "BLOCK",
        "cited_edges": ["U:101->USED_DEVICE->D:55"],
        "cited_policies": ["POL-FAKE-99"],
    }
    errors = validate_citations(adj, SAMPLE_GRAPH_EVIDENCE, SAMPLE_POLICY_EVIDENCE)
    assert len(errors) == 1
    assert "POL-FAKE-99" in errors[0]


def test_whitespace_normalization_allowed():
    adj = {
        "verdict": "BLOCK",
        "cited_edges": ["U:101 -> USED_DEVICE -> D:55"],
        "cited_policies": ["[POL-RNG-01]"],
    }
    assert validate_citations(adj, SAMPLE_GRAPH_EVIDENCE, SAMPLE_POLICY_EVIDENCE) == []
