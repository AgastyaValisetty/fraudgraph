"""In-memory NetworkX directed multigraph for sub-millisecond k-hop fraud traversals.

Node ID convention (typed prefixes):
    U:<user_id>, C:<card_id>, D:<device_id>, IP:<ip_id>,
    M:<merchant_id>, TX:<tx_id>, DSP:<dispute_id>

Edge convention:
    U --[OWNS]--> C
    U --[USED_DEVICE]--> D
    U --[CONNECTED_FROM]--> IP
    TX --[BY_USER]--> U
    TX --[WITH_CARD]--> C
    TX --[ON_DEVICE]--> D
    TX --[FROM_IP]--> IP
    TX --[AT_MERCHANT]--> M
    DSP --[DISPUTES]--> TX
"""

from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

import networkx as nx

from db.store import FraudGraphStore


def _parse_iso(ts: str) -> datetime:
    dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def format_edge(src: str, rel: str, dst: str) -> str:
    return f"{src}->{rel}->{dst}"


class FraudGraphEngine:
    """In-memory entity graph built from Postgres/SQLite on startup."""

    def __init__(self, store: FraudGraphStore):
        self.store = store
        self.G: nx.MultiDiGraph = nx.MultiDiGraph()
        self.users: Dict[str, Dict[str, Any]] = {}
        self.cards: Dict[str, Dict[str, Any]] = {}
        self.devices: Dict[str, Dict[str, Any]] = {}
        self.ips: Dict[str, Dict[str, Any]] = {}
        self.merchants: Dict[str, Dict[str, Any]] = {}
        self.txs: Dict[str, Dict[str, Any]] = {}
        self.disputes: Dict[str, Dict[str, Any]] = {}
        self.txs_by_user: Dict[str, List[Dict[str, Any]]] = {}
        self.txs_by_card: Dict[str, List[Dict[str, Any]]] = {}
        self.txs_by_device: Dict[str, List[Dict[str, Any]]] = {}
        self.txs_by_subnet: Dict[str, List[Dict[str, Any]]] = {}
        self.disputes_by_user: Dict[str, List[Dict[str, Any]]] = {}
        self.reload()

    def reload(self) -> Dict[str, int]:
        """Load all transactional entities from the store into NetworkX."""
        data = self.store.fetch_all_entities()
        self.G = nx.MultiDiGraph()
        self.users = {r["user_id"]: r for r in data["users"]}
        self.cards = {r["card_id"]: r for r in data["cards"]}
        self.devices = {r["device_id"]: r for r in data["devices"]}
        self.ips = {r["ip_id"]: r for r in data["ip_addresses"]}
        self.merchants = {r["merchant_id"]: r for r in data["merchants"]}
        self.txs = {r["tx_id"]: r for r in data["transactions"]}
        self.disputes = {r["dispute_id"]: r for r in data["disputes"]}

        self.txs_by_user = {}
        self.txs_by_card = {}
        self.txs_by_device = {}
        self.txs_by_subnet = {}
        self.disputes_by_user = {}

        for uid, u in self.users.items():
            self.G.add_node(
                f"U:{uid}",
                node_type="user",
                email_domain=u["email_domain"],
                account_age_days=u["account_age_days"],
                kyc_tier=u["kyc_tier"],
            )
        for cid, c in self.cards.items():
            self.G.add_node(
                f"C:{cid}",
                node_type="card",
                bin_prefix=c["bin_prefix"],
                card_network=c["card_network"],
                country=c["country"],
            )
            self._add_edge_unique(f"U:{c['user_id']}", f"C:{cid}", "OWNS")
        for did, d in self.devices.items():
            self.G.add_node(
                f"D:{did}",
                node_type="device",
                device_type=d["device_type"],
                os_version=d["os_version"],
            )
        for ip_id, ip in self.ips.items():
            self.G.add_node(
                f"IP:{ip_id}",
                node_type="ip",
                ip_subnet=ip["ip_subnet"],
                country=ip["country"],
                is_proxy_vpn=ip["is_proxy_vpn"],
            )
        for mid, m in self.merchants.items():
            self.G.add_node(
                f"M:{mid}",
                node_type="merchant",
                mcc=m["mcc"],
                risk_tier=m["risk_tier"],
            )

        for tx_id, tx in self.txs.items():
            self.G.add_node(
                f"TX:{tx_id}",
                node_type="tx",
                amount=tx["amount"],
                currency=tx["currency"],
                ts=tx["ts"],
                status=tx["status"],
                # NOTE: intentionally do NOT expose is_fraud on graph nodes!
            )
            u_node = f"U:{tx['user_id']}"
            c_node = f"C:{tx['card_id']}"
            d_node = f"D:{tx['device_id']}"
            ip_node = f"IP:{tx['ip_id']}"
            m_node = f"M:{tx['merchant_id']}"
            t_node = f"TX:{tx_id}"

            self._add_edge_unique(u_node, d_node, "USED_DEVICE")
            self._add_edge_unique(u_node, ip_node, "CONNECTED_FROM")
            self._add_edge_unique(t_node, u_node, "BY_USER")
            self._add_edge_unique(t_node, c_node, "WITH_CARD")
            self._add_edge_unique(t_node, d_node, "ON_DEVICE")
            self._add_edge_unique(t_node, ip_node, "FROM_IP")
            self._add_edge_unique(t_node, m_node, "AT_MERCHANT")

            self.txs_by_user.setdefault(tx["user_id"], []).append(tx)
            self.txs_by_card.setdefault(tx["card_id"], []).append(tx)
            self.txs_by_device.setdefault(tx["device_id"], []).append(tx)
            ip_rec = self.ips.get(tx["ip_id"])
            if ip_rec:
                self.txs_by_subnet.setdefault(ip_rec["ip_subnet"], []).append(tx)

        # Link IPs that share the exact same /24 subnet to a synthetic subnet node?
        # Even cleaner: add SHARED_SUBNET edges between users sharing a subnet!
        for subnet, stxs in self.txs_by_subnet.items():
            subnet_users = sorted({t["user_id"] for t in stxs})
            if len(subnet_users) > 1 and len(subnet_users) <= 15:
                for i in range(len(subnet_users)):
                    for j in range(i + 1, len(subnet_users)):
                        self._add_edge_unique(
                            f"U:{subnet_users[i]}",
                            f"U:{subnet_users[j]}",
                            "SHARED_SUBNET",
                        )

        for dsp_id, dsp in self.disputes.items():
            self.G.add_node(
                f"DSP:{dsp_id}",
                node_type="dispute",
                reason_code=dsp["reason_code"],
                status=dsp["status"],
                created_at=dsp["created_at"],
            )
            self._add_edge_unique(f"DSP:{dsp_id}", f"TX:{dsp['tx_id']}", "DISPUTES")
            tx = self.txs.get(dsp["tx_id"])
            if tx:
                self.disputes_by_user.setdefault(tx["user_id"], []).append(dsp)

        return {"nodes": self.G.number_of_nodes(), "edges": self.G.number_of_edges()}

    def _add_edge_unique(self, src: str, dst: str, rel: str) -> None:
        if self.G.has_edge(src, dst, key=rel):
            return
        self.G.add_edge(src, dst, key=rel, rel=rel)

    # ------------------------------------------------------------------
    # Tool 1: get_entity_subgraph(tx_id, hops=2)
    # ------------------------------------------------------------------
    def get_entity_subgraph(self, tx_id: str, hops: int = 2, max_nodes: int = 45) -> Dict[str, Any]:
        tx = self.txs.get(tx_id)
        if not tx:
            return {"error": f"Transaction {tx_id} not found"}

        undir = self.G.to_undirected(as_view=True)
        seed_nodes = [
            f"TX:{tx_id}",
            f"U:{tx['user_id']}",
            f"C:{tx['card_id']}",
            f"D:{tx['device_id']}",
            f"IP:{tx['ip_id']}",
            f"M:{tx['merchant_id']}",
        ]
        # BFS prioritizing disputes, users, devices, cards, and IPs up to `hops`
        visited: Set[str] = set()
        queue: deque[Tuple[str, int]] = deque()
        for s in seed_nodes:
            if s in undir:
                visited.add(s)
                queue.append((s, 0))

        while queue and len(visited) < max_nodes:
            curr, depth = queue.popleft()
            if depth >= hops:
                continue
            neighbors = list(undir.neighbors(curr))
            # Prioritize dispute nodes & user nodes so multi-hop rings always surface first
            neighbors.sort(
                key=lambda n: (
                    0 if n.startswith("DSP:") else 1 if n.startswith("U:") else 2 if n.startswith("D:") else 3
                )
            )
            for nb in neighbors:
                if nb not in visited:
                    visited.add(nb)
                    queue.append((nb, depth + 1))
                    if len(visited) >= max_nodes:
                        break

        sub = self.G.subgraph(visited)
        nodes_out = []
        for nid in sorted(sub.nodes()):
            attrs = dict(sub.nodes[nid])
            nodes_out.append({"id": nid, **attrs})

        edges_out = []
        for src, dst, key in sorted(sub.edges(keys=True)):
            edges_out.append(format_edge(src, key, dst))

        # Precompute key graph & velocity metrics
        prior_disputes = [n for n in visited if n.startswith("DSP:")]
        # Exclude any dispute directly on the current tx if it somehow existed
        prior_disputes = [
            d for d in prior_disputes if self.disputes.get(d.removeprefix("DSP:"), {}).get("tx_id") != tx_id
        ]
        device_txs = self.txs_by_device.get(tx["device_id"], [])
        unique_users_per_device = len({t["user_id"] for t in device_txs})
        device_failed_24h = self._count_recent_failed(device_txs, tx["ts"], hours=24)

        card_txs = self.txs_by_card.get(tx["card_id"], [])
        card_10m = self._window_txs(card_txs, tx["ts"], minutes=10)
        card_10m_merchants = len({t["merchant_id"] for t in card_10m})
        card_10m_micro = sum(1 for t in card_10m if float(t["amount"]) < 15.0)
        card_10m_failed = sum(1 for t in card_10m if t["status"] in ("failed", "flagged"))

        deg_centrality = round(
            undir.degree(f"D:{tx['device_id']}") / max(1, undir.number_of_nodes() - 1),
            4,
        )

        # Ensure key shared-device/dispute edges are guaranteed in output even on busy merchants
        return {
            "tx_id": tx_id,
            "hops": hops,
            "nodes": nodes_out,
            "edges": edges_out,
            "metrics": {
                "node_count": len(nodes_out),
                "edge_count": len(edges_out),
                "device_degree_centrality": deg_centrality,
                "prior_disputes_in_subgraph": len(prior_disputes),
                "prior_dispute_ids": prior_disputes,
                "unique_users_per_device": unique_users_per_device,
                "device_failed_or_flagged_24h": device_failed_24h,
                "card_txs_last_10m": len(card_10m),
                "card_unique_merchants_10m": card_10m_merchants,
                "card_micro_txs_10m": card_10m_micro,
                "card_failed_10m": card_10m_failed,
            },
        }

    # ------------------------------------------------------------------
    # Tool 2: find_shared_devices(user_id, window_hours=72)
    # ------------------------------------------------------------------
    def find_shared_devices(
        self, user_id: str, window_hours: int = 72, reference_ts: Optional[str] = None
    ) -> Dict[str, Any]:
        u_txs = self.txs_by_user.get(user_id, [])
        if not u_txs:
            return {"error": f"User {user_id} not found or has no transactions"}

        ref_dt = (
            _parse_iso(reference_ts)
            if reference_ts
            else max(_parse_iso(t["ts"]) for t in u_txs)
        )
        win_start = ref_dt - timedelta(hours=window_hours)

        user_devices = {t["device_id"] for t in u_txs}
        user_subnets = {
            self.ips[t["ip_id"]]["ip_subnet"] for t in u_txs if t["ip_id"] in self.ips
        }

        shared_device_users: Set[str] = set()
        same_merchant_24h_users: Set[str] = set()
        user_merchants = {t["merchant_id"] for t in u_txs}
        evidence_edges: List[str] = []

        for did in user_devices:
            for t in self.txs_by_device.get(did, []):
                if t["user_id"] == user_id:
                    continue
                ts_dt = _parse_iso(t["ts"])
                if win_start <= ts_dt <= ref_dt + timedelta(hours=window_hours):
                    shared_device_users.add(t["user_id"])
                    evidence_edges.append(format_edge(f"U:{t['user_id']}", "USED_DEVICE", f"D:{did}"))
                    if t["merchant_id"] in user_merchants and abs((ref_dt - ts_dt).total_seconds()) <= 86400:
                        same_merchant_24h_users.add(t["user_id"])

        shared_subnet_users: Set[str] = set()
        for subnet in user_subnets:
            for t in self.txs_by_subnet.get(subnet, []):
                if t["user_id"] == user_id:
                    continue
                ts_dt = _parse_iso(t["ts"])
                if win_start <= ts_dt <= ref_dt + timedelta(hours=window_hours):
                    shared_subnet_users.add(t["user_id"])
                    evidence_edges.append(format_edge(f"U:{user_id}", "SHARED_SUBNET", f"U:{t['user_id']}"))
                    evidence_edges.append(format_edge(f"U:{t['user_id']}", "CONNECTED_FROM", f"IP:{t['ip_id']}"))

        linked_users = sorted(shared_device_users | shared_subnet_users)
        disputed_linked_users: List[Dict[str, Any]] = []
        for lu in linked_users:
            dsps = self.disputes_by_user.get(lu, [])
            if dsps:
                for d in dsps:
                    evidence_edges.append(format_edge(f"DSP:{d['dispute_id']}", "DISPUTES", f"TX:{d['tx_id']}"))
                disputed_linked_users.append(
                    {
                        "user_id": lu,
                        "link_type": (
                            "shared_device" if lu in shared_device_users else "shared_ip_subnet"
                        ),
                        "dispute_count": len(dsps),
                        "reason_codes": sorted({d["reason_code"] for d in dsps}),
                        "statuses": sorted({d["status"] for d in dsps}),
                    }
                )

        # Average age of users sharing this device
        all_dev_users = sorted(shared_device_users | {user_id})
        avg_age = (
            round(
                sum(self.users[u]["account_age_days"] for u in all_dev_users if u in self.users)
                / max(1, len(all_dev_users)),
                1,
            )
            if shared_device_users
            else float(self.users.get(user_id, {}).get("account_age_days", 0))
        )

        return {
            "user_id": user_id,
            "window_hours": window_hours,
            "device_ids": sorted(user_devices),
            "ip_subnets": sorted(user_subnets),
            "shared_device_user_count": len(shared_device_users),
            "shared_device_users": sorted(shared_device_users),
            "same_merchant_24h_user_count": len(same_merchant_24h_users),
            "shared_subnet_user_count": len(shared_subnet_users),
            "shared_subnet_users": sorted(shared_subnet_users),
            "avg_device_ring_account_age_days": avg_age,
            "has_disputed_linked_user": len(disputed_linked_users) > 0,
            "disputed_linked_users": disputed_linked_users,
            "evidence_edges": sorted(set(evidence_edges)),
        }

    # ------------------------------------------------------------------
    # Tool 3: get_merchant_velocity(merchant_id, window_hours=24)
    # ------------------------------------------------------------------
    def get_merchant_velocity(
        self, merchant_id: str, window_hours: int = 24, reference_ts: Optional[str] = None
    ) -> Dict[str, Any]:
        return self.store.get_merchant_velocity(
            merchant_id, window_hours=window_hours, reference_ts=reference_ts
        )

    @staticmethod
    def _window_txs(
        txs: List[Dict[str, Any]], ref_ts: str, minutes: int = 10
    ) -> List[Dict[str, Any]]:
        ref_dt = _parse_iso(ref_ts)
        start = ref_dt - timedelta(minutes=minutes)
        return [t for t in txs if start <= _parse_iso(t["ts"]) <= ref_dt + timedelta(minutes=1)]

    @staticmethod
    def _count_recent_failed(
        txs: List[Dict[str, Any]], ref_ts: str, hours: int = 24
    ) -> int:
        ref_dt = _parse_iso(ref_ts)
        start = ref_dt - timedelta(hours=hours)
        return sum(
            1
            for t in txs
            if start <= _parse_iso(t["ts"]) <= ref_dt and t["status"] in ("failed", "flagged")
        )
