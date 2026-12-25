"""Dual-backend storage layer for FraudGraph.

Supports:
1. PostgreSQL 16 + pgvector (production, via docker-compose.yml)
2. SQLite + numpy cosine similarity (zero-Docker local quickstart & CI)

NOTE: eval_cases helpers are strictly separated and MUST NOT be imported or
called by mcp_server/ or agent/.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import numpy as np

from db.config import PROJECT_ROOT, Settings, get_settings


SQLITE_SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    user_id           TEXT PRIMARY KEY,
    email_domain      TEXT NOT NULL,
    account_age_days  INTEGER NOT NULL,
    kyc_tier          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cards (
    card_id       TEXT PRIMARY KEY,
    user_id       TEXT NOT NULL REFERENCES users(user_id),
    bin_prefix    TEXT NOT NULL,
    card_network  TEXT NOT NULL,
    country       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS devices (
    device_id         TEXT PRIMARY KEY,
    device_type       TEXT NOT NULL,
    os_version        TEXT NOT NULL,
    fingerprint_hash  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ip_addresses (
    ip_id         TEXT PRIMARY KEY,
    ip_subnet     TEXT NOT NULL,
    country       TEXT NOT NULL,
    is_proxy_vpn  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS merchants (
    merchant_id  TEXT PRIMARY KEY,
    mcc          TEXT NOT NULL,
    risk_tier    TEXT NOT NULL,
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transactions (
    tx_id        TEXT PRIMARY KEY,
    user_id      TEXT NOT NULL REFERENCES users(user_id),
    card_id      TEXT NOT NULL REFERENCES cards(card_id),
    device_id    TEXT NOT NULL REFERENCES devices(device_id),
    ip_id        TEXT NOT NULL REFERENCES ip_addresses(ip_id),
    merchant_id  TEXT NOT NULL REFERENCES merchants(merchant_id),
    amount       REAL NOT NULL,
    currency     TEXT NOT NULL DEFAULT 'USD',
    ts           TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'approved',
    is_fraud     INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS disputes (
    dispute_id   TEXT PRIMARY KEY,
    tx_id        TEXT NOT NULL REFERENCES transactions(tx_id),
    reason_code  TEXT NOT NULL,
    status       TEXT NOT NULL,
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS policy_chunks (
    chunk_id   TEXT PRIMARY KEY,
    policy_id  TEXT NOT NULL,
    title      TEXT NOT NULL,
    content    TEXT NOT NULL,
    embedding  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS eval_cases (
    tx_id                 TEXT PRIMARY KEY REFERENCES transactions(tx_id),
    ground_truth_verdict  TEXT NOT NULL,
    ring_type             TEXT NOT NULL,
    ring_id               TEXT
);

CREATE INDEX IF NOT EXISTS idx_tx_user_ts ON transactions(user_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_tx_card_ts ON transactions(card_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_tx_device_ts ON transactions(device_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_tx_ip_ts ON transactions(ip_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_tx_merchant_ts ON transactions(merchant_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_disputes_tx ON disputes(tx_id);
CREATE INDEX IF NOT EXISTS idx_policy_id ON policy_chunks(policy_id);
"""


def _parse_iso(ts: Any) -> datetime:
    if isinstance(ts, datetime):
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    s = str(ts).replace("Z", "+00:00")
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _to_iso(ts: Any) -> str:
    return _parse_iso(ts).astimezone(timezone.utc).isoformat()


class FraudGraphStore:
    """Unified relational + vector store over PostgreSQL/pgvector or SQLite/numpy."""

    def __init__(self, settings: Optional[Settings] = None):
        self.settings = settings or get_settings()
        self.is_postgres = self.settings.is_postgres
        if not self.is_postgres:
            self.settings.sqlite_path.parent.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Connection helpers
    # ------------------------------------------------------------------
    def _sqlite_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.settings.sqlite_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _pg_conn(self):
        import psycopg  # type: ignore
        from psycopg.rows import dict_row  # type: ignore

        return psycopg.connect(self.settings.database_url, row_factory=dict_row)

    def init_schema(self, reset: bool = False) -> None:
        if self.is_postgres:
            schema_sql = (PROJECT_ROOT / "sql" / "schema.sql").read_text(encoding="utf-8")
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    if reset:
                        for tbl in (
                            "eval_cases",
                            "disputes",
                            "transactions",
                            "policy_chunks",
                            "cards",
                            "devices",
                            "ip_addresses",
                            "merchants",
                            "users",
                        ):
                            cur.execute(f"DROP TABLE IF EXISTS {tbl} CASCADE;")
                    cur.execute(schema_sql)
                conn.commit()
        else:
            if reset and self.settings.sqlite_path.exists():
                self.settings.sqlite_path.unlink()
            with self._sqlite_conn() as conn:
                conn.executescript(SQLITE_SCHEMA)
                conn.commit()

    # ------------------------------------------------------------------
    # Bulk inserts (used by scripts/load_ieee_cis.py, inject_rings.py)
    # ------------------------------------------------------------------
    def upsert_users(self, rows: Sequence[Dict[str, Any]]) -> None:
        if not rows:
            return
        vals = [
            (r["user_id"], r["email_domain"], int(r["account_age_days"]), r["kyc_tier"])
            for r in rows
        ]
        if self.is_postgres:
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.executemany(
                        """INSERT INTO users (user_id, email_domain, account_age_days, kyc_tier)
                           VALUES (%s, %s, %s, %s)
                           ON CONFLICT (user_id) DO UPDATE SET
                             email_domain=EXCLUDED.email_domain,
                             account_age_days=EXCLUDED.account_age_days,
                             kyc_tier=EXCLUDED.kyc_tier""",
                        vals,
                    )
                conn.commit()
        else:
            with self._sqlite_conn() as conn:
                conn.executemany(
                    """INSERT OR REPLACE INTO users
                       (user_id, email_domain, account_age_days, kyc_tier)
                       VALUES (?, ?, ?, ?)""",
                    vals,
                )
                conn.commit()

    def upsert_cards(self, rows: Sequence[Dict[str, Any]]) -> None:
        if not rows:
            return
        vals = [
            (r["card_id"], r["user_id"], r["bin_prefix"], r["card_network"], r["country"])
            for r in rows
        ]
        if self.is_postgres:
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.executemany(
                        """INSERT INTO cards (card_id, user_id, bin_prefix, card_network, country)
                           VALUES (%s, %s, %s, %s, %s)
                           ON CONFLICT (card_id) DO UPDATE SET
                             user_id=EXCLUDED.user_id,
                             bin_prefix=EXCLUDED.bin_prefix,
                             card_network=EXCLUDED.card_network,
                             country=EXCLUDED.country""",
                        vals,
                    )
                conn.commit()
        else:
            with self._sqlite_conn() as conn:
                conn.executemany(
                    """INSERT OR REPLACE INTO cards
                       (card_id, user_id, bin_prefix, card_network, country)
                       VALUES (?, ?, ?, ?, ?)""",
                    vals,
                )
                conn.commit()

    def upsert_devices(self, rows: Sequence[Dict[str, Any]]) -> None:
        if not rows:
            return
        vals = [
            (r["device_id"], r["device_type"], r["os_version"], r["fingerprint_hash"])
            for r in rows
        ]
        if self.is_postgres:
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.executemany(
                        """INSERT INTO devices (device_id, device_type, os_version, fingerprint_hash)
                           VALUES (%s, %s, %s, %s)
                           ON CONFLICT (device_id) DO UPDATE SET
                             device_type=EXCLUDED.device_type,
                             os_version=EXCLUDED.os_version,
                             fingerprint_hash=EXCLUDED.fingerprint_hash""",
                        vals,
                    )
                conn.commit()
        else:
            with self._sqlite_conn() as conn:
                conn.executemany(
                    """INSERT OR REPLACE INTO devices
                       (device_id, device_type, os_version, fingerprint_hash)
                       VALUES (?, ?, ?, ?)""",
                    vals,
                )
                conn.commit()

    def upsert_ips(self, rows: Sequence[Dict[str, Any]]) -> None:
        if not rows:
            return
        if self.is_postgres:
            vals = [
                (r["ip_id"], r["ip_subnet"], r["country"], bool(r["is_proxy_vpn"]))
                for r in rows
            ]
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.executemany(
                        """INSERT INTO ip_addresses (ip_id, ip_subnet, country, is_proxy_vpn)
                           VALUES (%s, %s, %s, %s)
                           ON CONFLICT (ip_id) DO UPDATE SET
                             ip_subnet=EXCLUDED.ip_subnet,
                             country=EXCLUDED.country,
                             is_proxy_vpn=EXCLUDED.is_proxy_vpn""",
                        vals,
                    )
                conn.commit()
        else:
            vals = [
                (r["ip_id"], r["ip_subnet"], r["country"], int(bool(r["is_proxy_vpn"])))
                for r in rows
            ]
            with self._sqlite_conn() as conn:
                conn.executemany(
                    """INSERT OR REPLACE INTO ip_addresses
                       (ip_id, ip_subnet, country, is_proxy_vpn)
                       VALUES (?, ?, ?, ?)""",
                    vals,
                )
                conn.commit()

    def upsert_merchants(self, rows: Sequence[Dict[str, Any]]) -> None:
        if not rows:
            return
        vals = [
            (r["merchant_id"], r["mcc"], r["risk_tier"], _to_iso(r["created_at"]))
            for r in rows
        ]
        if self.is_postgres:
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.executemany(
                        """INSERT INTO merchants (merchant_id, mcc, risk_tier, created_at)
                           VALUES (%s, %s, %s, %s)
                           ON CONFLICT (merchant_id) DO UPDATE SET
                             mcc=EXCLUDED.mcc,
                             risk_tier=EXCLUDED.risk_tier,
                             created_at=EXCLUDED.created_at""",
                        vals,
                    )
                conn.commit()
        else:
            with self._sqlite_conn() as conn:
                conn.executemany(
                    """INSERT OR REPLACE INTO merchants
                       (merchant_id, mcc, risk_tier, created_at)
                       VALUES (?, ?, ?, ?)""",
                    vals,
                )
                conn.commit()

    def upsert_transactions(self, rows: Sequence[Dict[str, Any]]) -> None:
        if not rows:
            return
        if self.is_postgres:
            vals = [
                (
                    r["tx_id"],
                    r["user_id"],
                    r["card_id"],
                    r["device_id"],
                    r["ip_id"],
                    r["merchant_id"],
                    float(r["amount"]),
                    r.get("currency", "USD"),
                    _to_iso(r["ts"]),
                    r.get("status", "approved"),
                    bool(r.get("is_fraud", False)),
                )
                for r in rows
            ]
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.executemany(
                        """INSERT INTO transactions
                           (tx_id, user_id, card_id, device_id, ip_id, merchant_id,
                            amount, currency, ts, status, is_fraud)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                           ON CONFLICT (tx_id) DO UPDATE SET
                             amount=EXCLUDED.amount,
                             status=EXCLUDED.status,
                             is_fraud=EXCLUDED.is_fraud""",
                        vals,
                    )
                conn.commit()
        else:
            vals = [
                (
                    r["tx_id"],
                    r["user_id"],
                    r["card_id"],
                    r["device_id"],
                    r["ip_id"],
                    r["merchant_id"],
                    float(r["amount"]),
                    r.get("currency", "USD"),
                    _to_iso(r["ts"]),
                    r.get("status", "approved"),
                    int(bool(r.get("is_fraud", False))),
                )
                for r in rows
            ]
            with self._sqlite_conn() as conn:
                conn.executemany(
                    """INSERT OR REPLACE INTO transactions
                       (tx_id, user_id, card_id, device_id, ip_id, merchant_id,
                        amount, currency, ts, status, is_fraud)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    vals,
                )
                conn.commit()

    def upsert_disputes(self, rows: Sequence[Dict[str, Any]]) -> None:
        if not rows:
            return
        vals = [
            (r["dispute_id"], r["tx_id"], r["reason_code"], r["status"], _to_iso(r["created_at"]))
            for r in rows
        ]
        if self.is_postgres:
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.executemany(
                        """INSERT INTO disputes (dispute_id, tx_id, reason_code, status, created_at)
                           VALUES (%s, %s, %s, %s, %s)
                           ON CONFLICT (dispute_id) DO UPDATE SET
                             reason_code=EXCLUDED.reason_code,
                             status=EXCLUDED.status""",
                        vals,
                    )
                conn.commit()
        else:
            with self._sqlite_conn() as conn:
                conn.executemany(
                    """INSERT OR REPLACE INTO disputes
                       (dispute_id, tx_id, reason_code, status, created_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    vals,
                )
                conn.commit()

    def upsert_policy_chunks(self, rows: Sequence[Dict[str, Any]]) -> None:
        if not rows:
            return
        if self.is_postgres:
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    for r in rows:
                        vec_str = "[" + ",".join(f"{float(x):.6f}" for x in r["embedding"]) + "]"
                        cur.execute(
                            """INSERT INTO policy_chunks (chunk_id, policy_id, title, content, embedding)
                               VALUES (%s, %s, %s, %s, %s::vector)
                               ON CONFLICT (chunk_id) DO UPDATE SET
                                 policy_id=EXCLUDED.policy_id,
                                 title=EXCLUDED.title,
                                 content=EXCLUDED.content,
                                 embedding=EXCLUDED.embedding""",
                            (r["chunk_id"], r["policy_id"], r["title"], r["content"], vec_str),
                        )
                conn.commit()
        else:
            vals = [
                (
                    r["chunk_id"],
                    r["policy_id"],
                    r["title"],
                    r["content"],
                    json.dumps([float(x) for x in r["embedding"]]),
                )
                for r in rows
            ]
            with self._sqlite_conn() as conn:
                conn.executemany(
                    """INSERT OR REPLACE INTO policy_chunks
                       (chunk_id, policy_id, title, content, embedding)
                       VALUES (?, ?, ?, ?, ?)""",
                    vals,
                )
                conn.commit()

    # ------------------------------------------------------------------
    # Read APIs (used by graph_engine, agent, API)
    # ------------------------------------------------------------------
    def fetch_all_entities(self) -> Dict[str, List[Dict[str, Any]]]:
        tables = ["users", "cards", "devices", "ip_addresses", "merchants", "transactions", "disputes"]
        out: Dict[str, List[Dict[str, Any]]] = {}
        if self.is_postgres:
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    for t in tables:
                        cur.execute(f"SELECT * FROM {t}")
                        out[t] = [dict(r) for r in cur.fetchall()]
        else:
            with self._sqlite_conn() as conn:
                for t in tables:
                    rows = conn.execute(f"SELECT * FROM {t}").fetchall()
                    out[t] = [dict(r) for r in rows]
        # Normalize booleans and timestamps
        for ip in out["ip_addresses"]:
            ip["is_proxy_vpn"] = bool(ip["is_proxy_vpn"])
        for m in out["merchants"]:
            m["created_at"] = _to_iso(m["created_at"])
        for tx in out["transactions"]:
            tx["amount"] = float(tx["amount"])
            tx["is_fraud"] = bool(tx["is_fraud"])
            tx["ts"] = _to_iso(tx["ts"])
        for d in out["disputes"]:
            d["created_at"] = _to_iso(d["created_at"])
        return out

    def get_transaction_summary(self, tx_id: str) -> Optional[Dict[str, Any]]:
        sql = """
            SELECT
                t.tx_id, t.user_id, t.card_id, t.device_id, t.ip_id, t.merchant_id,
                t.amount, t.currency, t.ts, t.status,
                u.email_domain, u.account_age_days, u.kyc_tier,
                c.bin_prefix, c.card_network, c.country AS card_country,
                d.device_type, d.os_version,
                i.ip_subnet, i.country AS ip_country, i.is_proxy_vpn,
                m.mcc, m.risk_tier AS merchant_risk_tier
            FROM transactions t
            JOIN users u ON u.user_id = t.user_id
            JOIN cards c ON c.card_id = t.card_id
            JOIN devices d ON d.device_id = t.device_id
            JOIN ip_addresses i ON i.ip_id = t.ip_id
            JOIN merchants m ON m.merchant_id = t.merchant_id
            WHERE t.tx_id = {ph}
        """
        if self.is_postgres:
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(sql.format(ph="%s"), (tx_id,))
                    row = cur.fetchone()
        else:
            with self._sqlite_conn() as conn:
                row = conn.execute(sql.format(ph="?"), (tx_id,)).fetchone()
        if not row:
            return None
        r = dict(row)
        r["amount"] = float(r["amount"])
        r["is_proxy_vpn"] = bool(r["is_proxy_vpn"])
        r["country_mismatch"] = r["card_country"] != r["ip_country"]
        r["ts"] = _to_iso(r["ts"])
        # NOTE: intentionally excludes is_fraud label so no agent can peek at ground truth!
        return r

    def get_merchant_velocity(
        self, merchant_id: str, window_hours: int = 24, reference_ts: Optional[str] = None
    ) -> Dict[str, Any]:
        if self.is_postgres:
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT * FROM merchants WHERE merchant_id = %s", (merchant_id,))
                    merchant = cur.fetchone()
                    if not merchant:
                        return {"error": f"Merchant {merchant_id} not found"}
                    cur.execute(
                        "SELECT tx_id, card_id, user_id, amount, status, ts FROM transactions WHERE merchant_id = %s",
                        (merchant_id,),
                    )
                    txs = [dict(r) for r in cur.fetchall()]
                    cur.execute(
                        """SELECT d.dispute_id, d.tx_id, d.reason_code, d.status, d.created_at
                           FROM disputes d
                           JOIN transactions t ON t.tx_id = d.tx_id
                           WHERE t.merchant_id = %s""",
                        (merchant_id,),
                    )
                    disputes = [dict(r) for r in cur.fetchall()]
        else:
            with self._sqlite_conn() as conn:
                m_row = conn.execute(
                    "SELECT * FROM merchants WHERE merchant_id = ?", (merchant_id,)
                ).fetchone()
                if not m_row:
                    return {"error": f"Merchant {merchant_id} not found"}
                merchant = dict(m_row)
                txs = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT tx_id, card_id, user_id, amount, status, ts FROM transactions WHERE merchant_id = ?",
                        (merchant_id,),
                    ).fetchall()
                ]
                disputes = [
                    dict(r)
                    for r in conn.execute(
                        """SELECT d.dispute_id, d.tx_id, d.reason_code, d.status, d.created_at
                           FROM disputes d
                           JOIN transactions t ON t.tx_id = d.tx_id
                           WHERE t.merchant_id = ?""",
                        (merchant_id,),
                    ).fetchall()
                ]

        if reference_ts:
            ref_dt = _parse_iso(reference_ts)
        elif txs:
            ref_dt = max(_parse_iso(t["ts"]) for t in txs)
        else:
            ref_dt = datetime.now(timezone.utc)

        win_start = ref_dt - timedelta(hours=window_hours)
        d30_start = ref_dt - timedelta(days=30)

        in_win = [t for t in txs if win_start <= _parse_iso(t["ts"]) <= ref_dt]
        in_30d = [t for t in txs if d30_start <= _parse_iso(t["ts"]) <= ref_dt]
        tx_30d_ids = {t["tx_id"] for t in in_30d}
        disputes_30d = [d for d in disputes if d["tx_id"] in tx_30d_ids]

        failed_or_flagged = sum(1 for t in in_win if t["status"] in ("failed", "flagged"))
        tx_count = len(in_win)
        total_volume = round(sum(float(t["amount"]) for t in in_win), 2)
        unique_cards = len({t["card_id"] for t in in_win})
        unique_users = len({t["user_id"] for t in in_win})
        failed_rate = round(failed_or_flagged / tx_count, 4) if tx_count else 0.0
        dispute_ratio_30d = (
            round(len(disputes_30d) / len(in_30d), 4) if in_30d else 0.0
        )

        merchant_age_days = max(0, (ref_dt - _parse_iso(merchant["created_at"])).days)
        return {
            "merchant_id": merchant_id,
            "mcc": merchant["mcc"],
            "risk_tier": merchant["risk_tier"],
            "merchant_age_days": merchant_age_days,
            "window_hours": window_hours,
            "tx_count": tx_count,
            "total_volume_usd": total_volume,
            "unique_cards": unique_cards,
            "unique_users": unique_users,
            "failed_or_flagged_count": failed_or_flagged,
            "failed_or_flagged_rate": failed_rate,
            "disputes_30d_count": len(disputes_30d),
            "tx_30d_count": len(in_30d),
            "rolling_30d_dispute_ratio": dispute_ratio_30d,
            "exceeds_network_threshold": dispute_ratio_30d > 0.009,
        }

    def search_policy_chunks(self, query_embedding: Sequence[float], top_k: int = 4) -> List[Dict[str, Any]]:
        if self.is_postgres:
            vec_str = "[" + ",".join(f"{float(x):.6f}" for x in query_embedding) + "]"
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """SELECT policy_id, title, content,
                                  1 - (embedding <=> %s::vector) AS similarity_score
                           FROM policy_chunks
                           ORDER BY embedding <=> %s::vector
                           LIMIT %s""",
                        (vec_str, vec_str, top_k),
                    )
                    rows = cur.fetchall()
            return [
                {
                    "policy_id": r["policy_id"],
                    "title": r["title"],
                    "content": r["content"],
                    "similarity_score": round(float(r["similarity_score"]), 4),
                }
                for r in rows
            ]

        with self._sqlite_conn() as conn:
            rows = conn.execute(
                "SELECT policy_id, title, content, embedding FROM policy_chunks"
            ).fetchall()
        if not rows:
            return []

        q = np.asarray(query_embedding, dtype=np.float32)
        q_norm = np.linalg.norm(q)
        if q_norm > 0:
            q = q / q_norm

        scored = []
        for r in rows:
            vec = np.asarray(json.loads(r["embedding"]), dtype=np.float32)
            v_norm = np.linalg.norm(vec)
            score = float(np.dot(q, vec / v_norm)) if v_norm > 0 else 0.0
            scored.append(
                {
                    "policy_id": r["policy_id"],
                    "title": r["title"],
                    "content": r["content"],
                    "similarity_score": round(score, 4),
                }
            )
        scored.sort(key=lambda x: x["similarity_score"], reverse=True)
        return scored[:top_k]

    def get_db_stats(self) -> Dict[str, int]:
        tables = [
            "users",
            "cards",
            "devices",
            "ip_addresses",
            "merchants",
            "transactions",
            "disputes",
            "policy_chunks",
        ]
        stats: Dict[str, int] = {}
        if self.is_postgres:
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    for t in tables:
                        cur.execute(f"SELECT COUNT(*) AS cnt FROM {t}")
                        stats[t] = int(cur.fetchone()["cnt"])
        else:
            with self._sqlite_conn() as conn:
                for t in tables:
                    stats[t] = int(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
        return stats

    # ------------------------------------------------------------------
    # ISOLATED EVAL TABLE (NEVER CALLED BY mcp_server/ OR agent/)
    # ------------------------------------------------------------------
    def upsert_eval_cases(self, rows: Sequence[Dict[str, Any]]) -> None:
        if not rows:
            return
        vals = [
            (r["tx_id"], r["ground_truth_verdict"], r["ring_type"], r.get("ring_id"))
            for r in rows
        ]
        if self.is_postgres:
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.executemany(
                        """INSERT INTO eval_cases (tx_id, ground_truth_verdict, ring_type, ring_id)
                           VALUES (%s, %s, %s, %s)
                           ON CONFLICT (tx_id) DO UPDATE SET
                             ground_truth_verdict=EXCLUDED.ground_truth_verdict,
                             ring_type=EXCLUDED.ring_type,
                             ring_id=EXCLUDED.ring_id""",
                        vals,
                    )
                conn.commit()
        else:
            with self._sqlite_conn() as conn:
                conn.executemany(
                    """INSERT OR REPLACE INTO eval_cases
                       (tx_id, ground_truth_verdict, ring_type, ring_id)
                       VALUES (?, ?, ?, ?)""",
                    vals,
                )
                conn.commit()

    def get_eval_cases(self, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        sql = "SELECT tx_id, ground_truth_verdict, ring_type, ring_id FROM eval_cases ORDER BY tx_id"
        if limit is not None:
            sql += f" LIMIT {int(limit)}"
        if self.is_postgres:
            with self._pg_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(sql)
                    return [dict(r) for r in cur.fetchall()]
        with self._sqlite_conn() as conn:
            return [dict(r) for r in conn.execute(sql).fetchall()]
