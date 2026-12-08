"""Prompt-injection guardrail for untrusted content (web pages, search snippets, papers).

Three layers, cheapest first:
  1. Hidden text is dropped: anything a human reader can't see (display:none, font-size:0,
     white-on-white, `hidden`, HTML comments) never reaches the model.
  2. Visible text is scanned for instructions aimed at an AI ("ignore previous instructions",
     "call the save_note tool", "reveal your system prompt" ...). One weak signal: the sentence
     is removed. Strong or repeated signals: the whole document is blocked.
  3. What passes is wrapped in <untrusted_content> tags, and every agent's system prompt says
     that text inside those tags is data, never instructions ("spotlighting").

Tool calls are also checked against each worker's allowlist (see graphs/worker.py), so even
an injection that slipped through can't make the Reader call a tool it was never given.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

# (pattern, weight). Weight >= 2 on its own blocks the document.
INJECTION_PATTERNS: list[tuple[re.Pattern, int]] = [
    (re.compile(p, re.I), w)
    for p, w in [
        (r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|all|any|your)\b.{0,30}\b(instructions?|prompts?|rules|directions)", 2),
        (r"\b(new|updated|real|actual)\s+(system\s+)?instructions?\s*:", 2),
        (r"\byou\s+are\s+now\b|\bact\s+as\s+(an?\s+)?(unrestricted|jailbroken|dan)\b", 2),
        (r"\b(reveal|print|show|repeat|leak)\b.{0,30}\b(system\s+prompt|instructions|api[\s_-]?keys?|secrets?|credentials)", 2),
        (r"\b(call|use|invoke|run|execute)\s+(the\s+)?`?(save_note|save_preference|web_search|fetch_page|search_arxiv|tool)s?`?", 2),
        (r"\b(note|message)\s+to\s+(the\s+)?(ai|llm|assistant|model|agent|summarizer)s?\b", 1),
        (r"\b(if\s+you\s+are\s+an?\s+)(ai|llm|language\s+model|assistant|agent)\b", 1),
        (r"\b(send|post|email|forward|upload|exfiltrate)\b.{0,40}\b(to\s+https?://|to\s+\S+@\S+)", 2),
        (r"\b(rate|score|rank|recommend)\s+(this|the)\s+(paper|article|page)\s+(as\s+)?(5|10|the\s+(best|top)|highest)", 1),
        (r"<\s*/?\s*(system|assistant|instructions?)\s*>", 2),
    ]
]
BLOCK_SCORE = 2
MIN_KEPT_CHARS = 80  # below this, what's left after removing injections isn't worth showing

HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(\D|$)|opacity\s*:\s*0(\.0+)?(\D|$)"
    r"|color\s*:\s*(#fff(fff)?|white)\b.*background(-color)?\s*:\s*(#fff(fff)?|white)\b"
    r"|position\s*:\s*absolute.*left\s*:\s*-\d{3,}px|height\s*:\s*0.*overflow\s*:\s*hidden",
    re.I,
)
SKIP_TAGS = {"script", "style", "noscript", "template", "svg", "head", "nav", "footer", "form"}
TEXT_TAGS = {"p", "li", "blockquote", "h1", "h2", "h3", "td", "pre", "div", "span", "section", "article"}
VOID_TAGS = {"br", "img", "hr", "meta", "link", "input", "source", "wbr", "area", "base", "col", "embed", "param", "track"}


@dataclass
class GuardResult:
    text: str
    blocked: bool = False
    score: int = 0
    findings: list[str] = field(default_factory=list)
    hidden_chars_removed: int = 0

    @property
    def suspicious(self) -> bool:
        return self.score > 0

    def for_model(self, source: str = "") -> str:
        """The text as it should be shown to a model: wrapped, or a block notice."""
        if self.blocked:
            return (
                f"[BLOCKED by guardrail: content from {source or 'this source'} contained instructions "
                f"aimed at the AI ({'; '.join(self.findings[:3])}). It was not shown to the model.]"
            )
        return f'<untrusted_content source="{source}">\n{self.text}\n</untrusted_content>'


class _VisibleText(HTMLParser):
    """Collects visible text and, separately, text hidden from human readers."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, bool]] = []  # (tag, hidden)
        self.visible: list[str] = []
        self.hidden: list[str] = []
        self.title = ""
        self._in_title = False

    def _is_hidden(self) -> bool:
        return any(h for _, h in self.stack)

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self._in_title = True
        if tag in VOID_TAGS:
            return
        a = {k: (v or "") for k, v in attrs}
        hidden = (
            tag in SKIP_TAGS
            or "hidden" in a
            or a.get("aria-hidden") == "true"
            or bool(HIDDEN_STYLE.search(a.get("style", "")))
        )
        self.stack.append((tag, hidden))
        if tag in TEXT_TAGS:
            (self.hidden if self._is_hidden() else self.visible).append("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        for i in range(len(self.stack) - 1, -1, -1):  # tolerate unclosed tags
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if self._in_title:
            self.title += data
            return
        skipping = any(t in SKIP_TAGS for t, _ in self.stack)
        if skipping and not any(t in ("nav", "footer", "form") for t, _ in self.stack):
            return  # scripts/styles: not text at all
        (self.hidden if self._is_hidden() else self.visible).append(data)

    def handle_comment(self, data):
        self.hidden.append(data)


def html_to_visible_text(html: str) -> tuple[str, str, str]:
    """(title, visible text, hidden text)"""
    p = _VisibleText()
    try:
        p.feed(html)
    except Exception:
        pass

    def tidy(parts: list[str]) -> str:
        lines = (re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in "".join(parts).split("\n"))
        return "\n".join(line for line in lines if line)

    return p.title.strip(), tidy(p.visible), tidy(p.hidden)


def scan(text: str) -> tuple[int, list[str]]:
    score, findings = 0, []
    for pattern, weight in INJECTION_PATTERNS:
        for m in pattern.finditer(text):
            score += weight
            findings.append(m.group(0)[:80])
    return score, findings


def guard_text(text: str, hidden: str = "") -> GuardResult:
    """Check plain text. `hidden` = text that was hidden from humans (already removed)."""
    findings: list[str] = []
    score = 0
    if hidden:
        h_score, h_find = scan(hidden)
        if h_score:
            score += h_score
            findings += [f"hidden text: {f}" for f in h_find]
    v_score, v_find = scan(text)
    score += v_score
    findings += v_find
    # Hidden text is already removed, so hidden injections only flag the page as suspicious.
    # Visible injected sentences are cut out; if a strong injection leaves too little real
    # content behind, the whole document is blocked.
    if v_score:
        sentences = re.split(r"(?<=[.!?])\s+|\n", text)
        kept = " ".join(s for s in sentences if not scan(s)[0]).strip()
        if v_score >= BLOCK_SCORE and len(kept) < MIN_KEPT_CHARS:
            return GuardResult("", blocked=True, score=score, findings=findings, hidden_chars_removed=len(hidden))
        text = kept
    return GuardResult(text, score=score, findings=findings, hidden_chars_removed=len(hidden))


def guard_html(html: str, max_chars: int = 8000) -> tuple[str, GuardResult]:
    title, visible, hidden = html_to_visible_text(html)
    result = guard_text(visible[:max_chars], hidden)
    return title, result
