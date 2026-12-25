-- FraudGraph PostgreSQL 16 + pgvector Schema
-- Single database for transactional entities, disputes, policy chunk vectors,
-- and an isolated eval_cases table (never exposed to MCP tools).

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS users (
    user_id           TEXT PRIMARY KEY,
    email_domain      TEXT NOT NULL,
    account_age_days  INTEGER NOT NULL CHECK (account_age_days >= 0),
    kyc_tier          TEXT NOT NULL CHECK (kyc_tier IN ('unverified', 'basic', 'verified', 'enhanced'))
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
    is_proxy_vpn  BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS merchants (
    merchant_id  TEXT PRIMARY KEY,
    mcc          TEXT NOT NULL,
    risk_tier    TEXT NOT NULL CHECK (risk_tier IN ('low', 'medium', 'high', 'critical')),
    created_at   TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS transactions (
    tx_id        TEXT PRIMARY KEY,
    user_id      TEXT NOT NULL REFERENCES users(user_id),
    card_id      TEXT NOT NULL REFERENCES cards(card_id),
    device_id    TEXT NOT NULL REFERENCES devices(device_id),
    ip_id        TEXT NOT NULL REFERENCES ip_addresses(ip_id),
    merchant_id  TEXT NOT NULL REFERENCES merchants(merchant_id),
    amount       NUMERIC(12, 2) NOT NULL CHECK (amount >= 0),
    currency     TEXT NOT NULL DEFAULT 'USD',
    ts           TIMESTAMPTZ NOT NULL,
    status       TEXT NOT NULL DEFAULT 'approved' CHECK (status IN ('approved', 'failed', 'flagged')),
    is_fraud     BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS disputes (
    dispute_id   TEXT PRIMARY KEY,
    tx_id        TEXT NOT NULL REFERENCES transactions(tx_id),
    reason_code  TEXT NOT NULL,
    status       TEXT NOT NULL CHECK (status IN ('open', 'lost', 'won', 'pending')),
    created_at   TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS policy_chunks (
    chunk_id   TEXT PRIMARY KEY,
    policy_id  TEXT NOT NULL,
    title      TEXT NOT NULL,
    content    TEXT NOT NULL,
    embedding  VECTOR(384)
);

-- Isolated ground-truth evaluation table.
-- NEVER queried by mcp_server/ or agent/.
CREATE TABLE IF NOT EXISTS eval_cases (
    tx_id                 TEXT PRIMARY KEY REFERENCES transactions(tx_id),
    ground_truth_verdict  TEXT NOT NULL CHECK (ground_truth_verdict IN ('APPROVE', 'STEP_UP_AUTH', 'BLOCK')),
    ring_type             TEXT NOT NULL,
    ring_id               TEXT
);

-- Indexes for fast temporal & entity lookups
CREATE INDEX IF NOT EXISTS idx_tx_user_ts ON transactions(user_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_tx_card_ts ON transactions(card_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_tx_device_ts ON transactions(device_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_tx_ip_ts ON transactions(ip_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_tx_merchant_ts ON transactions(merchant_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_disputes_tx ON disputes(tx_id);
CREATE INDEX IF NOT EXISTS idx_policy_id ON policy_chunks(policy_id);
CREATE INDEX IF NOT EXISTS idx_policy_embedding_hnsw
    ON policy_chunks USING hnsw (embedding vector_cosine_ops);
