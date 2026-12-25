"""Unit tests for FraudGraph NetworkX graph engine & ring detection."""

from __future__ import annotations

from pathlib import Path

from db.config import Settings
from db.store import FraudGraphStore
from mcp_server.graph_engine import FraudGraphEngine
from scripts.inject_rings import inject_rings
from scripts.load_ieee_cis import generate_synthetic_baseline


def _build_test_engine(tmp_path: Path) -> tuple[FraudGraphStore, FraudGraphEngine]:
    db_path = tmp_path / "test_fg.db"
    settings = Settings(database_url=f"sqlite:///{db_path.as_posix()}")
    store = FraudGraphStore(settings)
    store.init_schema(reset=True)
    generate_synthetic_baseline(store, n_transactions=120, seed=7)
    inject_rings(store, rings_per_type=2, seed=7)
    return store, FraudGraphEngine(store)


def test_shared_device_ring_detection(tmp_path: Path):
    store, ge = _build_test_engine(tmp_path)
    cases = [c for c in store.get_eval_cases() if c["ring_type"] == "shared_device_ring"]
    assert cases
    tx_id = cases[0]["tx_id"]
    tx = store.get_transaction_summary(tx_id)
    assert tx is not None

    sg = ge.get_entity_subgraph(tx_id, hops=2)
    assert sg["metrics"]["unique_users_per_device"] >= 4
    assert sg["metrics"]["prior_disputes_in_subgraph"] >= 1

    shared = ge.find_shared_devices(tx["user_id"], window_hours=72)
    assert shared["shared_device_user_count"] >= 3
    assert shared["has_disputed_linked_user"] is True
    assert any("USED_DEVICE" in e for e in shared["evidence_edges"])


def test_chargeback_mule_cluster_detection(tmp_path: Path):
    store, ge = _build_test_engine(tmp_path)
    cases = [c for c in store.get_eval_cases() if c["ring_type"] == "chargeback_mule"]
    assert cases
    tx_id = cases[0]["tx_id"]
    tx = store.get_transaction_summary(tx_id)
    assert tx is not None

    shared = ge.find_shared_devices(tx["user_id"], window_hours=72)
    assert shared["shared_subnet_user_count"] >= 1
    assert shared["has_disputed_linked_user"] is True
    assert any("SHARED_SUBNET" in e for e in shared["evidence_edges"])

    merch = ge.get_merchant_velocity(tx["merchant_id"], window_hours=24)
    assert merch["rolling_30d_dispute_ratio"] > 0.009
    assert merch["exceeds_network_threshold"] is True


def test_velocity_card_testing_detection(tmp_path: Path):
    store, ge = _build_test_engine(tmp_path)
    cases = [c for c in store.get_eval_cases() if c["ring_type"] == "velocity_card_test"]
    assert cases
    tx_id = cases[0]["tx_id"]
    sg = ge.get_entity_subgraph(tx_id, hops=2)
    assert sg["metrics"]["card_txs_last_10m"] >= 4
    assert sg["metrics"]["card_unique_merchants_10m"] >= 4
    assert sg["metrics"]["card_micro_txs_10m"] >= 4


def test_benign_clean_has_no_ring_signals(tmp_path: Path):
    store, ge = _build_test_engine(tmp_path)
    cases = [c for c in store.get_eval_cases() if c["ring_type"] == "benign_clean"]
    assert cases
    tx_id = cases[0]["tx_id"]
    tx = store.get_transaction_summary(tx_id)
    assert tx is not None
    # Verify is_fraud label is NEVER leaked into tx_summary
    assert "is_fraud" not in tx

    sg = ge.get_entity_subgraph(tx_id, hops=2)
    assert sg["metrics"]["unique_users_per_device"] == 1
    assert sg["metrics"]["prior_disputes_in_subgraph"] == 0
    shared = ge.find_shared_devices(tx["user_id"], window_hours=72)
    assert shared["shared_device_user_count"] == 0
    assert shared["has_disputed_linked_user"] is False
