"""Settings read from environment variables. No secrets live in code."""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    linq_api_token: str
    linq_number: str
    linq_api_base: str
    linq_webhook_secret: str
    supabase_url: str
    supabase_key: str
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model: str = "gpt-4o-mini"
    embed_model: str = "text-embedding-3-small"
    embed_dim: int = 1536

    @property
    def supabase_enabled(self) -> bool:
        return bool(self.supabase_url and self.supabase_key)

    @property
    def linq_enabled(self) -> bool:
        return bool(self.linq_api_token)

    @property
    def llm_enabled(self) -> bool:
        return bool(self.llm_api_key)


def _int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def load_settings() -> Settings:
    return Settings(
        linq_api_token=os.getenv("LINQ_API_TOKEN", "").strip(),
        linq_number=os.getenv("LINQ_NUMBER", "").strip(),
        linq_api_base=os.getenv(
            "LINQ_API_BASE", "https://api.linqapp.com/api/partner/v3"
        ).rstrip("/"),
        linq_webhook_secret=os.getenv("LINQ_WEBHOOK_SECRET", "").strip(),
        supabase_url=os.getenv("SUPABASE_URL", "").strip().rstrip("/"),
        # Server-side only: the service role key bypasses row level security.
        supabase_key=os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip(),
        llm_api_key=os.getenv("LLM_API_KEY", "").strip(),
        # Empty means the OpenAI default. Any OpenAI-compatible /v1 URL works.
        llm_base_url=os.getenv("LLM_BASE_URL", "").strip(),
        llm_model=os.getenv("LLM_MODEL", "").strip() or "gpt-4o-mini",
        embed_model=os.getenv("EMBED_MODEL", "").strip() or "text-embedding-3-small",
        embed_dim=_int("EMBED_DIM", 1536),
    )
