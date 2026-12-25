"""Environment-backed configuration for FraudGraph."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import List

from dotenv import load_dotenv
from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


class Settings(BaseModel):
    openrouter_api_key: str = Field(default_factory=lambda: os.getenv("OPENROUTER_API_KEY", ""))
    openrouter_base_url: str = Field(
        default_factory=lambda: os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1")
    )
    llm_model: str = Field(
        default_factory=lambda: os.getenv("LLM_MODEL", "nvidia/nemotron-3.5-lightning:free")
    )
    llm_fallback_models: List[str] = Field(
        default_factory=lambda: [
            m.strip()
            for m in os.getenv(
                "LLM_FALLBACK_MODELS",
                "google/gemma-4-26b-a4b-it:free,nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free,openrouter/free",
            ).split(",")
            if m.strip()
        ]
    )
    database_url: str = Field(
        default_factory=lambda: os.getenv("DATABASE_URL", "sqlite:///data/fraudgraph.db")
    )
    embedding_model: str = Field(
        default_factory=lambda: os.getenv("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5")
    )
    embedding_dim: int = Field(default_factory=lambda: int(os.getenv("EMBEDDING_DIM", "384")))
    mcp_transport: str = Field(default_factory=lambda: os.getenv("MCP_TRANSPORT", "stdio"))
    mcp_use_stdio_client: bool = Field(
        default_factory=lambda: os.getenv("MCP_USE_STDIO_CLIENT", "false").lower() == "true"
    )
    policies_dir: Path = Field(default_factory=lambda: PROJECT_ROOT / "data" / "policies")

    @property
    def is_postgres(self) -> bool:
        return self.database_url.startswith(("postgres://", "postgresql://"))

    @property
    def sqlite_path(self) -> Path:
        raw = self.database_url.removeprefix("sqlite:///").removeprefix("sqlite://")
        p = Path(raw)
        if not p.is_absolute():
            p = PROJECT_ROOT / p
        return p


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
