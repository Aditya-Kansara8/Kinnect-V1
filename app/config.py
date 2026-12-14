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

    @property
    def supabase_enabled(self) -> bool:
        return bool(self.supabase_url and self.supabase_key)

    @property
    def linq_enabled(self) -> bool:
        return bool(self.linq_api_token)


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
    )
