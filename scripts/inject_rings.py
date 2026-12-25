"""Deterministic multi-hop fraud ring injector + balanced eval_cases builder.

Injects 3 realistic fraud-ring archetypes + clean/ambiguous control cases
directly into the database and stores ground truth in the isolated `eval_cases`
table (never exposed to MCP tools or LangGraph agents).

Ring Types:
1. shared_device_ring   (BLOCK)        — 4-6 users sharing 1-2 devices at same merchant <24h
2. chargeback_mule      (BLOCK)        — User A (chargeback) shares IP subnet with User B -> high-dispute merchant
3. velocity_card_test   (BLOCK)        — Same card firing micro-txs (<$15) across 5+ merchants in <10 min
4. step_up_ambiguous    (STEP_UP_AUTH) — Mild anomalies (VPN/new account/single indirect dispute or country mismatch)
5. benign_clean         (APPROVE)      — Established verified users, clean 2-hop neighborhood, low-risk merchant

Usage:
    python -m scripts.inject_rings --rings-per-type 20 --seed 42
"""

from __future__ import annotations

import argparse
import hashlib
import random
from datetime import datetime, timedelta, timezone
from typing import Dict, List

from db.store import FraudGraphStore


BASE_TS = datetime(2026, 12, 20, 10, 0, 0, tzinfo=timezone.utc)


def _h(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:12]


def inject_rings(store: FraudGraphStore, rings_per_type: int = 20, seed: int = 42) -> Dict[str, int]:
    rng = random.Random(seed)
    users, cards, devices, ips, merchants, txs, disputes, eval_cases = (
        [],
        [],
        [],
        [],
        [],
        [],
        [],
        [],
    )

    # ------------------------------------------------------------------
    # 1. Shared Device Fraud Rings -> BLOCK
    # ------------------------------------------------------------------
    for r in range(rings_per_type):
        ring_id = f"RING_DEV_{r:03d}"
        n_members = rng.randint(4, 6)
        dev_id = f"D_RING_{r:03d}"
        merchant_id = f"M_RING_DEV_{r:03d}"
        ring_ts = BASE_TS + timedelta(hours=r * 3)

        devices.append(
            {
                "device_id": dev_id,
                "device_type": rng.choice(["mobile", "desktop"]),
                "os_version": "Android 14",
                "fingerprint_hash": _h(f"ring-dev-{r}"),
            }
        )
        merchants.append(
            {
                "merchant_id": merchant_id,
                "mcc": rng.choice(["5815", "5734", "6051"]),
                "risk_tier": "high",
                "created_at": (ring_ts - timedelta(days=rng.randint(25, 90))).isoformat(),
            }
        )

        last_tx_id = ""
        for m in range(n_members):
            uid = f"U_RDEV_{r:03d}_{m}"
            cid = f"C_RDEV_{r:03d}_{m}"
            ip_id = f"IP_RDEV_{r:03d}_{m}"
            tid = f"TX_RDEV_{r:03d}_{m}"
            users.append(
                {
                    "user_id": uid,
                    "email_domain": rng.choice(["protonmail.com", "temp-mail.org", "gmail.com"]),
                    "account_age_days": rng.randint(2, 24),
                    "kyc_tier": "unverified",
                }
            )
            cards.append(
                {
                    "card_id": cid,
                    "user_id": uid,
                    "bin_prefix": f"4{rng.randint(10000, 99999)}",
                    "card_network": "visa",
                    "country": "US",
                }
            )
            ips.append(
                {
                    "ip_id": ip_id,
                    "ip_subnet": f"172.16.{r % 250}.{m * 10}/24",
                    "country": "US",
                    "is_proxy_vpn": m % 2 == 0,
                }
            )
            tx_ts = ring_ts + timedelta(minutes=m * rng.randint(15, 90))
            txs.append(
                {
                    "tx_id": tid,
                    "user_id": uid,
                    "card_id": cid,
                    "device_id": dev_id,
                    "ip_id": ip_id,
                    "merchant_id": merchant_id,
                    "amount": round(rng.uniform(120.0, 480.0), 2),
                    "currency": "USD",
                    "ts": tx_ts.isoformat(),
                    "status": "flagged" if m == 0 else "approved",
                    "is_fraud": True,
                }
            )
            if m == 0:
                disputes.append(
                    {
                        "dispute_id": f"DSP_RDEV_{r:03d}",
                        "tx_id": tid,
                        "reason_code": "10.4",
                        "status": "open",
                        "created_at": (tx_ts + timedelta(hours=2)).isoformat(),
                    }
                )
            last_tx_id = tid

        # Evaluate the later member's transaction (no direct dispute on itself!)
        eval_cases.append(
            {
                "tx_id": last_tx_id,
                "ground_truth_verdict": "BLOCK",
                "ring_type": "shared_device_ring",
                "ring_id": ring_id,
            }
        )

    # ------------------------------------------------------------------
    # 2. Chargeback Mule Clusters -> BLOCK
    # ------------------------------------------------------------------
    for r in range(rings_per_type):
        ring_id = f"RING_MULE_{r:03d}"
        subnet = f"203.0.{r % 250}.0/24"
        mid = f"M_MULE_{r:03d}"
        ring_ts = BASE_TS + timedelta(hours=r * 2 + 1)

        merchants.append(
            {
                "merchant_id": mid,
                "mcc": rng.choice(["4829", "6051", "5944"]),
                "risk_tier": "critical",
                "created_at": (ring_ts - timedelta(days=rng.randint(15, 45))).isoformat(),
            }
        )

        # Account A: historical chargeback
        ua, ca, da, ipa, txa = (
            f"U_MULEA_{r:03d}",
            f"C_MULEA_{r:03d}",
            f"D_MULEA_{r:03d}",
            f"IP_MULEA_{r:03d}",
            f"TX_MULEA_{r:03d}",
        )
        users.append(
            {
                "user_id": ua,
                "email_domain": "gmail.com",
                "account_age_days": rng.randint(10, 40),
                "kyc_tier": "basic",
            }
        )
        cards.append(
            {
                "card_id": ca,
                "user_id": ua,
                "bin_prefix": "521234",
                "card_network": "mastercard",
                "country": "US",
            }
        )
        devices.append(
            {
                "device_id": da,
                "device_type": "desktop",
                "os_version": "Windows 11",
                "fingerprint_hash": _h(f"mule-a-{r}"),
            }
        )
        ips.append(
            {
                "ip_id": ipa,
                "ip_subnet": subnet,
                "country": "US",
                "is_proxy_vpn": True,
            }
        )
        txs.append(
            {
                "tx_id": txa,
                "user_id": ua,
                "card_id": ca,
                "device_id": da,
                "ip_id": ipa,
                "merchant_id": mid,
                "amount": round(rng.uniform(250.0, 650.0), 2),
                "currency": "USD",
                "ts": (ring_ts - timedelta(hours=18)).isoformat(),
                "status": "flagged",
                "is_fraud": True,
            }
        )
        disputes.append(
            {
                "dispute_id": f"DSP_MULEA_{r:03d}",
                "tx_id": txa,
                "reason_code": "10.4",
                "status": "lost",
                "created_at": (ring_ts - timedelta(hours=6)).isoformat(),
            }
        )

        # Extra disputed tx at same merchant to push rolling 30-day dispute ratio well above 0.9%
        # Account B: clean-looking account sharing IP subnet with A, paying high-dispute merchant M
        ub, cb, db, ipb, txb = (
            f"U_MULEB_{r:03d}",
            f"C_MULEB_{r:03d}",
            f"D_MULEB_{r:03d}",
            f"IP_MULEB_{r:03d}",
            f"TX_MULEB_{r:03d}",
        )
        users.append(
            {
                "user_id": ub,
                "email_domain": "outlook.com",
                "account_age_days": rng.randint(15, 60),
                "kyc_tier": "basic",
            }
        )
        cards.append(
            {
                "card_id": cb,
                "user_id": ub,
                "bin_prefix": "453211",
                "card_network": "visa",
                "country": "US",
            }
        )
        devices.append(
            {
                "device_id": db,
                "device_type": "mobile",
                "os_version": "iOS 18.1",
                "fingerprint_hash": _h(f"mule-b-{r}"),
            }
        )
        ips.append(
            {
                "ip_id": ipb,
                "ip_subnet": subnet,
                "country": "US",
                "is_proxy_vpn": False,
            }
        )
        txs.append(
            {
                "tx_id": txb,
                "user_id": ub,
                "card_id": cb,
                "device_id": db,
                "ip_id": ipb,
                "merchant_id": mid,
                "amount": round(rng.uniform(180.0, 520.0), 2),
                "currency": "USD",
                "ts": ring_ts.isoformat(),
                "status": "approved",
                "is_fraud": True,
            }
        )
        eval_cases.append(
            {
                "tx_id": txb,
                "ground_truth_verdict": "BLOCK",
                "ring_type": "chargeback_mule",
                "ring_id": ring_id,
            }
        )

    # ------------------------------------------------------------------
    # 3. Velocity Burst / Card Testing -> BLOCK
    # ------------------------------------------------------------------
    for r in range(rings_per_type):
        ring_id = f"RING_VEL_{r:03d}"
        uid = f"U_VEL_{r:03d}"
        cid = f"C_VEL_{r:03d}"
        did = f"D_VEL_{r:03d}"
        ipid = f"IP_VEL_{r:03d}"
        ring_ts = BASE_TS + timedelta(hours=r * 2 + 4)

        users.append(
            {
                "user_id": uid,
                "email_domain": "yahoo.com",
                "account_age_days": rng.randint(5, 30),
                "kyc_tier": "basic",
            }
        )
        cards.append(
            {
                "card_id": cid,
                "user_id": uid,
                "bin_prefix": "491600",
                "card_network": "visa",
                "country": "US",
            }
        )
        devices.append(
            {
                "device_id": did,
                "device_type": "desktop",
                "os_version": "macOS 15.0",
                "fingerprint_hash": _h(f"vel-dev-{r}"),
            }
        )
        ips.append(
            {
                "ip_id": ipid,
                "ip_subnet": f"192.0.{r % 250}.0/24",
                "country": "US",
                "is_proxy_vpn": False,
            }
        )

        last_tx_id = ""
        for k in range(5):
            mid = f"M_BASE_{((r * 5) + k) % 60:03d}"
            tid = f"TX_VEL_{r:03d}_{k}"
            tx_ts = ring_ts + timedelta(seconds=k * 95)  # 5 merchants in ~6.3 minutes
            txs.append(
                {
                    "tx_id": tid,
                    "user_id": uid,
                    "card_id": cid,
                    "device_id": did,
                    "ip_id": ipid,
                    "merchant_id": mid,
                    "amount": round(rng.uniform(1.0, 9.5), 2),
                    "currency": "USD",
                    "ts": tx_ts.isoformat(),
                    "status": "failed" if k in (1, 2) else "approved",
                    "is_fraud": True,
                }
            )
            last_tx_id = tid

        eval_cases.append(
            {
                "tx_id": last_tx_id,
                "ground_truth_verdict": "BLOCK",
                "ring_type": "velocity_card_test",
                "ring_id": ring_id,
            }
        )

    # ------------------------------------------------------------------
    # 4. Ambiguous / Moderate Risk -> STEP_UP_AUTH
    # ------------------------------------------------------------------
    for r in range(rings_per_type):
        uid = f"U_STEP_{r:03d}"
        cid = f"C_STEP_{r:03d}"
        did = f"D_STEP_{r:03d}"
        ipid = f"IP_STEP_{r:03d}"
        tid = f"TX_STEP_{r:03d}"
        mid = f"M_BASE_{r % 40:03d}"
        ts = BASE_TS + timedelta(hours=r * 2 + 6)

        users.append(
            {
                "user_id": uid,
                "email_domain": "gmail.com",
                "account_age_days": rng.randint(5, 13),
                "kyc_tier": "basic",
            }
        )
        cards.append(
            {
                "card_id": cid,
                "user_id": uid,
                "bin_prefix": "411111",
                "card_network": "visa",
                "country": "US",
            }
        )
        devices.append(
            {
                "device_id": did,
                "device_type": "mobile",
                "os_version": "iOS 18.2",
                "fingerprint_hash": _h(f"step-dev-{r}"),
            }
        )
        ips.append(
            {
                "ip_id": ipid,
                "ip_subnet": f"100.64.{r % 250}.0/24",
                "country": "CA" if r % 2 == 0 else "US",
                "is_proxy_vpn": True,
            }
        )
        txs.append(
            {
                "tx_id": tid,
                "user_id": uid,
                "card_id": cid,
                "device_id": did,
                "ip_id": ipid,
                "merchant_id": mid,
                "amount": round(rng.uniform(220.0, 580.0), 2),
                "currency": "USD",
                "ts": ts.isoformat(),
                "status": "approved",
                "is_fraud": False,
            }
        )
        eval_cases.append(
            {
                "tx_id": tid,
                "ground_truth_verdict": "STEP_UP_AUTH",
                "ring_type": "step_up_ambiguous",
                "ring_id": None,
            }
        )

    # ------------------------------------------------------------------
    # 5. Clean / Legitimate Controls -> APPROVE
    # ------------------------------------------------------------------
    for r in range(rings_per_type):
        uid = f"U_CLEAN_{r:03d}"
        cid = f"C_CLEAN_{r:03d}"
        did = f"D_CLEAN_{r:03d}"
        ipid = f"IP_CLEAN_{r:03d}"
        tid = f"TX_CLEAN_{r:03d}"
        mid = f"M_BASE_{r % 35:03d}"
        ts = BASE_TS + timedelta(hours=r * 2 + 8)

        users.append(
            {
                "user_id": uid,
                "email_domain": "gmail.com",
                "account_age_days": rng.randint(420, 1900),
                "kyc_tier": "verified",
            }
        )
        cards.append(
            {
                "card_id": cid,
                "user_id": uid,
                "bin_prefix": "424242",
                "card_network": "visa",
                "country": "US",
            }
        )
        devices.append(
            {
                "device_id": did,
                "device_type": "desktop",
                "os_version": "macOS 15.1",
                "fingerprint_hash": _h(f"clean-dev-{r}"),
            }
        )
        ips.append(
            {
                "ip_id": ipid,
                "ip_subnet": f"73.120.{r % 250}.0/24",
                "country": "US",
                "is_proxy_vpn": False,
            }
        )
        txs.append(
            {
                "tx_id": tid,
                "user_id": uid,
                "card_id": cid,
                "device_id": did,
                "ip_id": ipid,
                "merchant_id": mid,
                "amount": round(rng.uniform(18.0, 145.0), 2),
                "currency": "USD",
                "ts": ts.isoformat(),
                "status": "approved",
                "is_fraud": False,
            }
        )
        eval_cases.append(
            {
                "tx_id": tid,
                "ground_truth_verdict": "APPROVE",
                "ring_type": "benign_clean",
                "ring_id": None,
            }
        )

    store.upsert_users(users)
    store.upsert_cards(cards)
    store.upsert_devices(devices)
    store.upsert_ips(ips)
    store.upsert_merchants(merchants)
    store.upsert_transactions(txs)
    store.upsert_disputes(disputes)
    store.upsert_eval_cases(eval_cases)
    return {
        "eval_cases_injected": len(eval_cases),
        "disputes_injected": len(disputes),
        "txs_injected": len(txs),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Inject deterministic multi-hop fraud rings.")
    parser.add_argument("--rings-per-type", type=int, default=20)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    store = FraudGraphStore()
    store.init_schema(reset=False)
    summary = inject_rings(store, rings_per_type=args.rings_per_type, seed=args.seed)
    print("Injected fraud rings summary:", summary)
    print("DB stats:", store.get_db_stats())


if __name__ == "__main__":
    main()
