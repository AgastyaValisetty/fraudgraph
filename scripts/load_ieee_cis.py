"""Load & normalize IEEE-CIS Fraud Detection dataset into FraudGraph tables.

If Kaggle's `train_transaction.csv` and `train_identity.csv` exist under
`data/ieee-cis/`, this script ingests and normalizes a balanced subset.
Otherwise, it deterministically generates a realistic IEEE-CIS-schema baseline
dataset so the entire pipeline is 100% reproducible out of the box.

Usage:
    python -m scripts.load_ieee_cis --n-transactions 2500 --reset
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List

from db.config import PROJECT_ROOT
from db.store import FraudGraphStore


BASE_TS = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)
EMAIL_DOMAINS = [
    "gmail.com",
    "yahoo.com",
    "outlook.com",
    "icloud.com",
    "hotmail.com",
    "protonmail.com",
]
CARD_NETWORKS = ["visa", "mastercard", "amex", "discover"]
DEVICE_TYPES = ["desktop", "mobile", "tablet"]
OS_VERSIONS = ["iOS 18.2", "Android 15", "Windows 11", "macOS 15.1", "ChromeOS 131"]
COUNTRIES = ["US", "US", "US", "US", "CA", "GB", "DE", "AU"]
CLEAN_MCCS = ["5411", "5812", "5311", "5651", "5912", "4111", "5541", "5999"]
HIGH_RISK_MCCS = ["5734", "5815", "6051", "4829", "7995"]


def _short_hash(val: str) -> str:
    return hashlib.sha256(val.encode("utf-8")).hexdigest()[:12]


def load_from_kaggle_csv(
    store: FraudGraphStore, csv_dir: Path, n_transactions: int, seed: int
) -> Dict[str, int]:
    tx_path = csv_dir / "train_transaction.csv"
    id_path = csv_dir / "train_identity.csv"

    identity_map: Dict[str, Dict[str, str]] = {}
    if id_path.exists():
        with id_path.open(newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                identity_map[row["TransactionID"]] = row

    rng = random.Random(seed)
    users, cards, devices, ips, merchants, txs, disputes = {}, {}, {}, {}, {}, [], []
    with tx_path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = [row for _, row in zip(range(n_transactions), reader)]

    for row in rows:
        tid = f"TX_{row['TransactionID']}"
        ident = identity_map.get(row["TransactionID"], {})
        card_key = row.get("card1") or "0"
        email_dom = row.get("P_emaildomain") or "gmail.com"
        uid = f"U_{_short_hash(f'{card_key}:{email_dom}')}"
        cid = f"C_{card_key}"
        dev_info = ident.get("DeviceInfo") or f"generic-{rng.randint(1, 5000)}"
        did = f"D_{_short_hash(dev_info)}"
        ip_raw = row.get("addr1") or str(rng.randint(1, 250))
        ip_id = f"IP_{_short_hash(ip_raw)}"
        mid = f"M_{row.get('ProductCD', 'W')}_{rng.randint(1, 60)}"

        if uid not in users:
            users[uid] = {
                "user_id": uid,
                "email_domain": email_dom,
                "account_age_days": rng.randint(180, 1400),
                "kyc_tier": rng.choice(["verified", "verified", "enhanced", "basic"]),
            }
        if cid not in cards:
            cards[cid] = {
                "card_id": cid,
                "user_id": uid,
                "bin_prefix": (row.get("card1") or "411111")[:6].zfill(6),
                "card_network": (row.get("card4") or "visa").lower(),
                "country": "US",
            }
        if did not in devices:
            devices[did] = {
                "device_id": did,
                "device_type": (ident.get("DeviceType") or "desktop").lower(),
                "os_version": ident.get("id_30") or rng.choice(OS_VERSIONS),
                "fingerprint_hash": _short_hash(f"fp:{dev_info}"),
            }
        if ip_id not in ips:
            subnet_octet = int(_short_hash(ip_raw)[:2], 16) % 250 + 1
            ips[ip_id] = {
                "ip_id": ip_id,
                "ip_subnet": f"10.{subnet_octet}.42.0/24",
                "country": "US",
                "is_proxy_vpn": False,
            }
        if mid not in merchants:
            merchants[mid] = {
                "merchant_id": mid,
                "mcc": rng.choice(CLEAN_MCCS),
                "risk_tier": "low",
                "created_at": (BASE_TS - timedelta(days=rng.randint(240, 1200))).isoformat(),
            }

        is_fraud = row.get("isFraud") == "1"
        dt_sec = float(row.get("TransactionDT") or 0)
        ts = BASE_TS + timedelta(seconds=dt_sec % (20 * 86400))
        txs.append(
            {
                "tx_id": tid,
                "user_id": uid,
                "card_id": cid,
                "device_id": did,
                "ip_id": ip_id,
                "merchant_id": mid,
                "amount": round(float(row.get("TransactionAmt") or 25.0), 2),
                "currency": "USD",
                "ts": ts.isoformat(),
                "status": "flagged" if is_fraud else "approved",
                "is_fraud": is_fraud,
            }
        )
        if is_fraud and rng.random() < 0.35:
            disputes.append(
                {
                    "dispute_id": f"DSP_{row['TransactionID']}",
                    "tx_id": tid,
                    "reason_code": "10.4",
                    "status": "lost",
                    "created_at": (ts + timedelta(days=5)).isoformat(),
                }
            )

    store.upsert_users(list(users.values()))
    store.upsert_cards(list(cards.values()))
    store.upsert_devices(list(devices.values()))
    store.upsert_ips(list(ips.values()))
    store.upsert_merchants(list(merchants.values()))
    store.upsert_transactions(txs)
    store.upsert_disputes(disputes)
    return store.get_db_stats()


def generate_synthetic_baseline(
    store: FraudGraphStore, n_transactions: int, seed: int
) -> Dict[str, int]:
    """Generate clean, realistic IEEE-CIS-schema background transactions."""
    rng = random.Random(seed)
    n_users = max(200, n_transactions // 4)
    n_merchants = 60

    users: List[Dict] = []
    cards: List[Dict] = []
    devices: List[Dict] = []
    ips: List[Dict] = []
    merchants: List[Dict] = []

    for i in range(n_users):
        uid = f"U_BASE_{i:04d}"
        country = rng.choice(COUNTRIES)
        age = rng.randint(190, 1800) if rng.random() < 0.85 else rng.randint(20, 180)
        kyc = rng.choice(["verified", "verified", "enhanced", "basic"])
        users.append(
            {
                "user_id": uid,
                "email_domain": rng.choice(EMAIL_DOMAINS),
                "account_age_days": age,
                "kyc_tier": kyc,
            }
        )
        cards.append(
            {
                "card_id": f"C_BASE_{i:04d}",
                "user_id": uid,
                "bin_prefix": f"{rng.choice([4, 5, 3, 6])}{rng.randint(10000, 99999)}",
                "card_network": rng.choice(CARD_NETWORKS),
                "country": country,
            }
        )
        devices.append(
            {
                "device_id": f"D_BASE_{i:04d}",
                "device_type": rng.choice(DEVICE_TYPES),
                "os_version": rng.choice(OS_VERSIONS),
                "fingerprint_hash": _short_hash(f"base-device-{i}-{seed}"),
            }
        )
        ips.append(
            {
                "ip_id": f"IP_BASE_{i:04d}",
                "ip_subnet": f"198.{51 + (i // 250) % 10}.{i % 250}.0/24",
                "country": country,
                "is_proxy_vpn": False,
            }
        )

    for j in range(n_merchants):
        is_med = j >= 45
        merchants.append(
            {
                "merchant_id": f"M_BASE_{j:03d}",
                "mcc": rng.choice(HIGH_RISK_MCCS[:2] if is_med else CLEAN_MCCS),
                "risk_tier": "medium" if is_med else "low",
                "created_at": (BASE_TS - timedelta(days=rng.randint(220, 1500))).isoformat(),
            }
        )

    txs: List[Dict] = []
    disputes: List[Dict] = []
    for k in range(n_transactions):
        u_idx = rng.randrange(n_users)
        m_idx = rng.randrange(n_merchants)
        ts = BASE_TS + timedelta(minutes=rng.randint(0, 28 * 24 * 60))
        amount = round(max(8.0, rng.lognormvariate(3.8, 0.7)), 2)
        tx_id = f"TX_BASE_{k:05d}"
        txs.append(
            {
                "tx_id": tx_id,
                "user_id": users[u_idx]["user_id"],
                "card_id": cards[u_idx]["card_id"],
                "device_id": devices[u_idx]["device_id"],
                "ip_id": ips[u_idx]["ip_id"],
                "merchant_id": merchants[m_idx]["merchant_id"],
                "amount": amount,
                "currency": "USD",
                "ts": ts.isoformat(),
                "status": "approved",
                "is_fraud": False,
            }
        )

    store.upsert_users(users)
    store.upsert_cards(cards)
    store.upsert_devices(devices)
    store.upsert_ips(ips)
    store.upsert_merchants(merchants)
    store.upsert_transactions(txs)
    store.upsert_disputes(disputes)
    return store.get_db_stats()


def main() -> None:
    parser = argparse.ArgumentParser(description="Load IEEE-CIS or synthetic baseline transactions.")
    parser.add_argument("--n-transactions", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--csv-dir", type=Path, default=PROJECT_ROOT / "data" / "ieee-cis")
    args = parser.parse_args()

    store = FraudGraphStore()
    store.init_schema(reset=args.reset)

    if (args.csv_dir / "train_transaction.csv").exists():
        print(f"Loading IEEE-CIS CSVs from {args.csv_dir}...")
        stats = load_from_kaggle_csv(store, args.csv_dir, args.n_transactions, args.seed)
    else:
        print(
            f"No Kaggle CSV found at {args.csv_dir}; generating deterministic "
            f"IEEE-CIS-schema baseline ({args.n_transactions} transactions)..."
        )
        stats = generate_synthetic_baseline(store, args.n_transactions, args.seed)
    print("Database stats:", stats)


if __name__ == "__main__":
    main()
