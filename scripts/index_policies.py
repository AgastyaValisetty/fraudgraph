"""Chunk, embed, and upsert payment risk policy Markdown files into vector store.

Uses `BAAI/bge-small-en-v1.5` via `sentence-transformers` when installed, and
automatically falls back to a deterministic 384-dim feature-hashing embedder so
local tests and CI run offline in milliseconds with zero downloads.

Usage:
    python -m scripts.index_policies
"""

from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from typing import Dict, List, Sequence

import numpy as np

from db.config import get_settings
from db.store import FraudGraphStore


POLICY_HEADING_RE = re.compile(r"^##\s+\[(POL-[A-Z0-9-]+)\]\s+(.+)$", re.MULTILINE)
TOKEN_RE = re.compile(r"[a-z0-9_]+")

_EMBEDDER = None
_EMBEDDER_BACKEND = ""


def _hash_embed(text: str, dim: int = 384) -> List[float]:
    """Deterministic L2-normalized signed feature-hashing embedder (384-dim).

    Includes unigrams + bigrams so domain phrases like 'shared device',
    'chargeback mule', 'card testing', 'ip subnet', and 'dispute ratio'
    retrieve the exact relevant policy clauses accurately even offline.
    """
    vec = np.zeros(dim, dtype=np.float32)
    tokens = TOKEN_RE.findall(text.lower())
    features = list(tokens) + [f"{tokens[i]}_{tokens[i+1]}" for i in range(len(tokens) - 1)]
    for feat in features:
        h = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(h[:4], "little") % dim
        sign = 1.0 if (h[4] & 1) == 0 else -1.0
        vec[idx] += sign
    norm = float(np.linalg.norm(vec))
    if norm > 0 and math.isfinite(norm):
        vec /= norm
    return vec.tolist()


def embed_texts(texts: Sequence[str], dim: int = 384) -> List[List[float]]:
    global _EMBEDDER, _EMBEDDER_BACKEND
    if _EMBEDDER_BACKEND == "":
        try:
            from sentence_transformers import SentenceTransformer  # type: ignore

            model_name = get_settings().embedding_model
            _EMBEDDER = SentenceTransformer(model_name)
            _EMBEDDER_BACKEND = f"sentence-transformers:{model_name}"
        except Exception:
            _EMBEDDER_BACKEND = "hash-384"

    if _EMBEDDER is not None:
        embs = _EMBEDDER.encode(list(texts), normalize_embeddings=True)
        return [e.tolist() for e in embs]
    return [_hash_embed(t, dim=dim) for t in texts]


def get_embedder_backend() -> str:
    if _EMBEDDER_BACKEND == "":
        embed_texts(["init"])
    return _EMBEDDER_BACKEND


def parse_policy_markdown(path: Path) -> List[Dict[str, str]]:
    text = path.read_text(encoding="utf-8")
    matches = list(POLICY_HEADING_RE.finditer(text))
    chunks: List[Dict[str, str]] = []
    for i, m in enumerate(matches):
        policy_id = m.group(1).strip()
        title = m.group(2).strip()
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        content = text[start:end].strip()
        chunks.append(
            {
                "chunk_id": f"{policy_id}",
                "policy_id": policy_id,
                "title": title,
                "content": content,
            }
        )
    return chunks


def index_all_policies(store: FraudGraphStore) -> int:
    settings = store.settings
    chunks: List[Dict[str, str]] = []
    for md_file in sorted(settings.policies_dir.glob("*.md")):
        chunks.extend(parse_policy_markdown(md_file))
    if not chunks:
        raise FileNotFoundError(f"No policy rules found in {settings.policies_dir}")

    texts = [f"{c['policy_id']} {c['title']}\n{c['content']}" for c in chunks]
    embeddings = embed_texts(texts, dim=settings.embedding_dim)
    rows = [
        {
            "chunk_id": c["chunk_id"],
            "policy_id": c["policy_id"],
            "title": c["title"],
            "content": c["content"],
            "embedding": emb,
        }
        for c, emb in zip(chunks, embeddings)
    ]
    store.upsert_policy_chunks(rows)
    return len(rows)


def main() -> None:
    store = FraudGraphStore()
    store.init_schema(reset=False)
    n = index_all_policies(store)
    print(f"Indexed {n} policy rule chunks using backend: {get_embedder_backend()}")


if __name__ == "__main__":
    main()
