"""Settings from environment variables (and the repo's .env for local runs)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

AGENTS_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = AGENTS_DIR.parent


def load_dotenv(path: Path = REPO_DIR / ".env") -> None:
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


@dataclass(frozen=True)
class Settings:
    # "gemini" for real runs, "fake" for offline tests and demos
    llm_provider: str = "fake"
    gemini_api_key: str = ""
    cheap_model: str = "gemini-3.5-flash-lite"
    strong_model: str = "gemini-3.5-flash"
    # Vector store: a local folder, or a Qdrant Cloud URL + key
    qdrant_path: str = str(AGENTS_DIR / "data" / "qdrant")
    qdrant_url: str = ""
    qdrant_api_key: str = ""
    # "fastembed" (real, local CPU model) or "hash" (instant, for tests)
    embedder: str = "fastembed"
    pipeline_db: str = str(REPO_DIR / "pipeline" / "data" / "dev.db")
    digest_out: str = str(REPO_DIR / "web" / "src" / "data" / "digest.json")
    # Reliability limits
    max_supervisor_steps: int = 8
    max_worker_steps: int = 6
    llm_timeout_s: float = 60.0
    tool_timeout_s: float = 30.0
    # Semantic cache
    cache_threshold: float = 0.92
    cache_ttl_hours: float = 24.0
    # "mcp" = tools through our MCP server (production); "local" = same functions in-process
    tool_mode: str = "local"
    user_agent: str = "TrendingTechAgents/0.1 (research tracker; links back to sources)"
    cors_origins: list[str] = field(default_factory=lambda: ["*"])


def load_settings(**overrides) -> Settings:
    load_dotenv()
    env = os.environ
    key = env.get("GEMINI_API_KEY", "").strip()
    values = dict(
        llm_provider=env.get("LLM_PROVIDER") or ("gemini" if key else "fake"),
        gemini_api_key=key,
        cheap_model=env.get("CHEAP_MODEL", Settings.cheap_model),
        strong_model=env.get("STRONG_MODEL", Settings.strong_model),
        qdrant_path=env.get("QDRANT_PATH", Settings.qdrant_path),
        qdrant_url=env.get("QDRANT_URL", ""),
        qdrant_api_key=env.get("QDRANT_API_KEY", ""),
        embedder=env.get("EMBEDDER", Settings.embedder),
        pipeline_db=env.get("PIPELINE_DB", Settings.pipeline_db),
        digest_out=env.get("DIGEST_OUT", Settings.digest_out),
        tool_mode=env.get("TOOL_MODE", Settings.tool_mode),
        cors_origins=[o.strip() for o in env.get("CORS_ORIGINS", "*").split(",") if o.strip()],
    )
    values.update(overrides)
    return Settings(**values)
