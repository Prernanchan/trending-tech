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
    request_timeout: float
    user_agent: str


def load_dotenv(path: Path = PIPELINE_DIR.parent / ".env") -> None:
    """Read KEY=value lines from the repo's .env (local runs). Real env vars win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip('"').strip("'")
        if value:
            os.environ.setdefault(key.strip(), value)


def load_settings() -> Settings:
    load_dotenv()
    return Settings(
        db_path=Path(os.getenv("DB_PATH", PIPELINE_DIR / "data" / "dev.db")),
        sources_file=Path(os.getenv("SOURCES_FILE", PIPELINE_DIR / "sources.yaml")),
        request_timeout=float(os.getenv("REQUEST_TIMEOUT", "20")),
        user_agent=os.getenv(
            "USER_AGENT",
            "TrendingTechBot/0.1 (tech news summarizer; links back to publishers)",
        ),
    )
