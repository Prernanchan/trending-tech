"""Keyword-based topic filter. The LLM adds a second, smarter check in Phase 3."""

from __future__ import annotations

import re

from app.models import Category

AI_KEYWORDS = [
    r"AI", r"A\.I\.", r"artificial intelligence", r"machine learning", r"deep learning",
    r"LLMs?", r"large language models?", r"generative AI", r"GenAI", r"chatbots?",
    r"ChatGPT", r"GPT-?\d[\w.]*", r"OpenAI", r"Anthropic", r"Claude", r"Gemini",
    r"DeepMind", r"Mistral", r"Llama", r"DeepSeek", r"Qwen", r"Copilot",
    r"neural networks?", r"AI agents?", r"agentic", r"diffusion models?",
    r"Hugging ?Face", r"foundation models?", r"reinforcement learning",
    r"computer vision", r"robotaxis?", r"humanoid robots?",
]

SEMI_KEYWORDS = [
    r"semiconductors?", r"chips?", r"chipmakers?", r"microchips?", r"chiplets?",
    r"foundry", r"foundries", r"fabs?", r"wafers?", r"lithography", r"EUV",
    r"TSMC", r"Intel", r"AMD", r"Nvidia", r"Qualcomm", r"Broadcom", r"MediaTek",
    r"ASML", r"Micron", r"SK ?Hynix", r"Samsung Foundry", r"GlobalFoundries",
    r"Arm Holdings", r"RISC-V", r"GPUs?", r"CPUs?", r"NPUs?", r"TPUs?", r"HBM\d?e?",
    r"DRAM", r"NAND", r"transistors?", r"silicon(?!\s+valley)", r"\d+(?:\.\d+)?\s?nm",
    r"Blackwell", r"Rubin (?:GPUs?|CPX|Ultra)", r"CHIPS Act",
]


def _compile(words: list[str]) -> re.Pattern[str]:
    return re.compile(r"(?<!\w)(?:" + "|".join(words) + r")(?!\w)", re.IGNORECASE)


_AI_RE = _compile(AI_KEYWORDS)
_SEMI_RE = _compile(SEMI_KEYWORDS)


def _matches(pattern: re.Pattern[str], text: str) -> list[str]:
    found: dict[str, None] = {}
    for m in pattern.finditer(text):
        found.setdefault(m.group(0).lower(), None)
    return list(found)


def classify(
    title: str,
    snippet: str,
    source_category: Category,
    require_match: bool,
) -> tuple[Category | None, list[str]]:
    """Return (category, matched keywords). Category is None when the item is off-topic."""
    text = f"{title}\n{snippet}"
    ai_hits = _matches(_AI_RE, text)
    semi_hits = _matches(_SEMI_RE, text)

    if ai_hits and semi_hits:
        category: Category | None = "both"
    elif ai_hits:
        category = "ai"
    elif semi_hits:
        category = "semiconductor"
    else:
        category = None if require_match else source_category

    return category, ai_hits + semi_hits
