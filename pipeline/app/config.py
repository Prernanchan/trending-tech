"""Settings, read from environment variables with sensible local defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PIPELINE_DIR = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    db_path: Path
    sources_file: Path
    max_age_days: int
    request_timeout: float
    user_agent: str


def load_settings() -> Settings:
    return Settings(
        db_path=Path(os.getenv("DB_PATH", PIPELINE_DIR / "data" / "dev.db")),
        sources_file=Path(os.getenv("SOURCES_FILE", PIPELINE_DIR / "sources.yaml")),
        max_age_days=int(os.getenv("MAX_AGE_DAYS", "7")),
        request_timeout=float(os.getenv("REQUEST_TIMEOUT", "20")),
        user_agent=os.getenv(
            "USER_AGENT",
            "TrendingTechBot/0.1 (tech news summarizer; links back to publishers)",
        ),
    )
