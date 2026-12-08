"""Fetch an article page and pull out its readable text (paragraphs), using only the stdlib."""

from __future__ import annotations

import logging
import re
from html import unescape
from html.parser import HTMLParser

import httpx

log = logging.getLogger(__name__)

SKIP_TAGS = {"script", "style", "noscript", "nav", "footer", "header", "aside", "form", "svg", "figure"}
TEXT_TAGS = {"p", "blockquote", "li", "h2", "h3"}
MIN_PARAGRAPH = 40
MAX_CHARS = 8000


class _Extractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.capture_depth = 0
        self.buf: list[str] = []
        self.paragraphs: list[str] = []
        self.meta_description = ""

    def handle_starttag(self, tag, attrs):
        if tag == "meta":
            a = dict(attrs)
            if (a.get("name") or a.get("property") or "").lower() in ("description", "og:description"):
                self.meta_description = self.meta_description or (a.get("content") or "")
            return
        if tag in SKIP_TAGS:
            self.skip_depth += 1
        elif tag in TEXT_TAGS and not self.skip_depth:
            if self.capture_depth == 0:
                self.buf = []
            self.capture_depth += 1

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS and self.skip_depth:
            self.skip_depth -= 1
        elif tag in TEXT_TAGS and self.capture_depth:
            self.capture_depth -= 1
            if self.capture_depth == 0:
                text = re.sub(r"\s+", " ", "".join(self.buf)).strip()
                if len(text) >= MIN_PARAGRAPH:
                    self.paragraphs.append(text)

    def handle_data(self, data):
        if self.capture_depth and not self.skip_depth:
            self.buf.append(data)


def extract_text(html: str) -> str:
    parser = _Extractor()
    try:
        parser.feed(html)
    except Exception:  # malformed HTML: keep whatever was parsed
        pass
    seen: set[str] = set()
    out: list[str] = []
    total = 0
    for p in parser.paragraphs:
        if p in seen or re.search(r"cookie|subscribe|newsletter|all rights reserved", p, re.I):
            continue
        seen.add(p)
        out.append(p)
        total += len(p)
        if total >= MAX_CHARS:
            break
    text = "\n".join(out)
    if len(text) < 200 and parser.meta_description:
        text = (unescape(parser.meta_description) + "\n" + text).strip()
    return text[:MAX_CHARS]


def fetch_article_text(client: httpx.Client, url: str) -> str:
    """Readable text of the page, or "" if it can't be fetched (paywall, bot block, PDF...)."""
    try:
        r = client.get(url, follow_redirects=True, timeout=20)
    except httpx.HTTPError as e:
        log.info("could not fetch %s: %s", url, e)
        return ""
    if r.status_code >= 400 or "html" not in r.headers.get("content-type", ""):
        log.info("could not fetch %s: HTTP %s %s", url, r.status_code, r.headers.get("content-type"))
        return ""
    return extract_text(r.text)
