"""Free LLM providers: Google Gemini (main) and Cloudflare Workers AI (backup).

Both are called over plain HTTPS with httpx, so no extra SDKs are needed.
"""

from __future__ import annotations

import logging
import os
import time

import httpx

from app.summarize.base import (
    ProviderUnavailable,
    REQUIRED,
    RESPONSE_FIELDS,
    SYSTEM_PROMPT,
    QuotaExceeded,
    Summarizer,
    SummarizerError,
    Summary,
    build_prompt,
    parse_response,
)

log = logging.getLogger(__name__)

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
# Tried in order; a model that no longer exists (404) falls through to the next one.
# Gemini 2.5 is closed to new users (Dec 2026). Flash-Lite is plenty for summaries and has the most free quota.
GEMINI_DEFAULT_MODELS = ("gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.5-flash")
# Server-side errors worth retrying (503 = "model is experiencing high demand").
TRANSIENT = {500, 502, 503, 504}
RETRY_BACKOFF_S = 5.0

CF_URL = "https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{model}"
CF_DEFAULT_MODEL = "@cf/meta/llama-3.3-70b-instruct-fp8-fast"


def _gemini_schema() -> dict:
    def conv(spec: dict) -> dict:
        out = {"type": spec["type"].upper()}
        if "items" in spec:
            out["items"] = conv(spec["items"])
        return out

    return {
        "type": "OBJECT",
        "properties": {k: conv(v) for k, v in RESPONSE_FIELDS.items()},
        "required": REQUIRED,
        "propertyOrdering": REQUIRED,
    }


class GeminiSummarizer:
    name = "gemini"

    def __init__(self, api_key: str, client: httpx.Client, models: tuple[str, ...] | None = None):
        self.api_key = api_key
        self.client = client
        env_model = os.getenv("GEMINI_MODEL")
        self.models = list(models or ((env_model,) if env_model else GEMINI_DEFAULT_MODELS))

    def summarize(self, title: str, source: str, text: str) -> Summary:
        body = {
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": build_prompt(title, source, text)}]}],
            "generationConfig": {
                "temperature": 0.3,
                "responseMimeType": "application/json",
                "responseSchema": _gemini_schema(),
            },
        }
        last_error = "no Gemini model available (set GEMINI_MODEL)"
        for model in list(self.models):
            for attempt in range(3):
                r = self.client.post(
                    GEMINI_URL.format(model=model),
                    json=body,
                    headers={"x-goog-api-key": self.api_key},
                    timeout=60,
                )
                if r.status_code == 429 and attempt == 0:
                    log.info("Gemini rate limit hit; waiting 30s")
                    time.sleep(30)
                    continue
                if r.status_code in TRANSIENT and attempt < 2:
                    # Google-side overload ("high demand") or hiccup: back off and retry.
                    log.info("Gemini %s returned %s; retrying", model, r.status_code)
                    time.sleep(RETRY_BACKOFF_S * (attempt + 1))
                    continue
                break
            if r.status_code == 404:
                log.warning("Gemini model %s not available; dropping it", model)
                self.models.remove(model)
                continue
            if r.status_code in TRANSIENT:
                # Still overloaded after retries: try the next model for this article.
                last_error = f"Gemini {model} overloaded (HTTP {r.status_code})"
                log.warning("%s; trying the next model", last_error)
                continue
            if r.status_code == 429:
                raise QuotaExceeded("Gemini free quota used up for now")
            if r.status_code >= 400:
                raise SummarizerError(f"Gemini HTTP {r.status_code}: {r.text[:200]}")
            data = r.json()
            try:
                parts = data["candidates"][0]["content"]["parts"]
                raw = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            except (KeyError, IndexError) as e:
                reason = (data.get("promptFeedback") or {}).get("blockReason") or "no candidates"
                raise SummarizerError(f"Gemini returned no text ({reason})") from e
            return parse_response(raw, f"gemini/{model}")
        raise ProviderUnavailable(last_error)


class CloudflareSummarizer:
    name = "cloudflare"

    def __init__(self, account_id: str, api_token: str, client: httpx.Client, model: str | None = None):
        self.account_id = account_id
        self.api_token = api_token
        self.client = client
        self.model = model or os.getenv("CF_AI_MODEL") or CF_DEFAULT_MODEL

    def summarize(self, title: str, source: str, text: str) -> Summary:
        body = {
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT + " Reply with JSON only."},
                {"role": "user", "content": build_prompt(title, source, text)},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"type": "object", "properties": RESPONSE_FIELDS, "required": REQUIRED},
            },
            "max_tokens": 700,
            "temperature": 0.3,
        }
        r = self.client.post(
            CF_URL.format(account=self.account_id, model=self.model),
            json=body,
            headers={"Authorization": f"Bearer {self.api_token}"},
            timeout=90,
        )
        if r.status_code == 429:
            raise QuotaExceeded("Cloudflare Workers AI daily free allowance used up")
        if r.status_code >= 400:
            raise SummarizerError(f"Cloudflare HTTP {r.status_code}: {r.text[:200]}")
        result = (r.json() or {}).get("result") or {}
        raw = result.get("response", result)
        return parse_response(raw, f"cloudflare/{self.model.rsplit('/', 1)[-1]}")


class ChainSummarizer:
    """Try each provider in turn; one that runs out of quota is dropped for the rest of the run."""

    name = "chain"

    def __init__(self, providers: list[Summarizer]):
        self.providers = list(providers)

    def summarize(self, title: str, source: str, text: str) -> Summary:
        last: Exception | None = None
        for p in list(self.providers):
            try:
                return p.summarize(title, source, text)
            except QuotaExceeded as e:
                log.warning("%s: %s", p.name, e)
                self.providers.remove(p)
                last = e
            except (SummarizerError, httpx.HTTPError) as e:
                log.warning("%s failed: %s", p.name, e)
                last = e
        if not self.providers:
            raise QuotaExceeded(str(last) if last else "no provider left")
        if isinstance(last, ProviderUnavailable):
            raise ProviderUnavailable(str(last))
        raise SummarizerError(str(last) if last else "no provider configured")


def from_env(client: httpx.Client) -> ChainSummarizer | None:
    """Build the summarizer from environment variables; None if no provider is configured.

    SUMMARIZER = auto (default) | gemini | cloudflare
    """
    choice = os.getenv("SUMMARIZER", "auto").strip().lower()
    providers: list[Summarizer] = []
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    cf_account = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
    cf_token = os.getenv("CLOUDFLARE_AI_TOKEN", "").strip()
    if gemini_key and choice in ("auto", "gemini"):
        providers.append(GeminiSummarizer(gemini_key, client))
    if cf_account and cf_token and choice in ("auto", "cloudflare"):
        providers.append(CloudflareSummarizer(cf_account, cf_token, client))
    return ChainSummarizer(providers) if providers else None
