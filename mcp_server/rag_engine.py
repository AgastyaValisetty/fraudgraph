"""Policy RAG retriever over pgvector (or SQLite + numpy cosine fallback)."""

from __future__ import annotations

from typing import Any, Dict, List

from db.store import FraudGraphStore
from scripts.index_policies import embed_texts, get_embedder_backend


class PolicyRAGEngine:
    def __init__(self, store: FraudGraphStore):
        self.store = store

    def retrieve_policy_clauses(self, query: str, top_k: int = 4) -> List[Dict[str, Any]]:
        emb = embed_texts([query], dim=self.store.settings.embedding_dim)[0]
        return self.store.search_policy_chunks(emb, top_k=top_k)

    @property
    def backend(self) -> str:
        return get_embedder_backend()
