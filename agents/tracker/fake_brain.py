"""A rule-based stand-in for the LLM, so every graph runs offline (tests, CI, demos without a key).

It reads the `[task:...]` tag each prompt starts with and answers with simple heuristics
(word overlap, first sentences). It's not smart; it makes the plumbing testable.
"""

from __future__ import annotations

import json
import re

from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage

STOP = set("a an the of in on for to and or is are was were what which who how why does do did about with from "
           "by at it its this that these those be has have can could would should their there new latest".split())


def words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP and len(w) > 2}


def _task(messages: list[BaseMessage]) -> str:
    for m in messages:
        if isinstance(m, SystemMessage):
            t = re.search(r"\[task:(\w+)\]", str(m.content))
            if t:
                return t.group(1)
    return ""


def _field(text: str, name: str) -> str:
    m = re.search(rf"{name}:\s*(.*?)(?:\n[A-Z_]+:|\Z)", text, re.S)
    return m.group(1).strip() if m else ""


def _sentences(text: str) -> list[str]:
    text = re.sub(r"<[^>]+>", " ", text)
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", " ".join(text.split())) if len(s.strip()) > 20]


def default_responder(messages: list[BaseMessage], kwargs: dict) -> AIMessage | str:
    task = _task(messages)
    user = "\n".join(str(m.content) for m in messages if m.type == "human")
    tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
    tools = {getattr(t, "name", None) or (t.get("name") if isinstance(t, dict) else None) for t in kwargs.get("tools", [])}

    if task == "supervisor":
        hint = re.search(r"Rule-based hint:\s*(\w+)", user)
        return json.dumps({"next": hint.group(1) if hint else "finish", "reason": "following the plan"})

    if task == "searcher":
        if not tool_msgs and tools:
            topic = _field(user, "Topic") or "AI"
            calls = [{"name": "recent_from_pipeline", "args": {"days": 3, "limit": 10}, "id": "s1"}]
            if "search_arxiv" in tools:
                calls.append({"name": "search_arxiv", "args": {"query": topic, "max_results": 4}, "id": "s2"})
            return AIMessage(content="", tool_calls=[c for c in calls if c["name"] in tools])
        items = []
        for m in tool_msgs:
            try:
                data = json.loads(m.content)
            except (json.JSONDecodeError, TypeError):
                continue
            for d in data if isinstance(data, list) else []:
                if isinstance(d, dict) and d.get("url"):
                    items.append({"title": d.get("title", ""), "url": d["url"], "why": "recent and relevant"})
        return json.dumps(items[:8])

    if task == "reader":
        body = re.sub(r"Title:.*?\n|URL:.*?\n", "", user)
        sents = _sentences(body) or [_field(user, "Title") or "No details available."]
        return json.dumps({
            "summary": " ".join(sents[:2])[:400],
            "key_points": [s[:120] for s in sents[2:5]] or [sents[0][:120]],
            "why_it_matters": "It shows where AI and chip research is heading.",
            "importance": 3 + (len(body) > 800),
        })

    if task == "writer":
        try:
            items = json.loads(_field(user, "ITEMS_JSON"))
        except json.JSONDecodeError:
            items = []
        top, rest = items[:3], items[3:]
        lines = ["Here's what moved in AI and chips today.", "", "## Top stories"]
        for i in top:
            lines += ["", f"### [{i['title']}]({i['url']})", i["summary"], f"*Why it matters:* {i['why_it_matters']}"]
        if rest:
            lines += ["", "## Also worth a look"] + [f"- [{i['title']}]({i['url']}): {i['summary'][:120]}" for i in rest]
        return "\n".join(lines)

    if task == "route_question":
        q = _field(user, "QUESTION")
        ql = q.lower()
        if re.search(r"\b(hi|hello|thanks|thank you)\b", ql) or re.match(r"^(what is|explain|define)\b.{0,40}$", ql) and len(words(q)) <= 2:
            action = "direct"
        elif re.search(r"\b(today|this week|latest|just announced|breaking|right now)\b", ql):
            action = "fresh"
        else:
            action = "library"
        return json.dumps({"action": action, "query": " ".join(sorted(words(q))) or q})

    if task == "grade":
        q = words(_field(user, "QUESTION"))
        try:
            docs = json.loads(_field(user, "DOCS_JSON"))
        except json.JSONDecodeError:
            docs = []
        rel = [d["id"] for d in docs if len(q & words(d["title"] + " " + d["text"])) >= max(2, len(q) // 2)]
        return json.dumps({"relevant_ids": rel, "sufficient": bool(rel)})

    if task == "rewrite":
        q = _field(user, "QUESTION")
        return json.dumps({"query": " ".join(sorted(words(q))) + " paper"})

    if task == "answer":
        q = _field(user, "QUESTION")
        sources = re.findall(r"\[(\d+)\] (.+?) \(", user)
        if not sources:
            if "SOURCES" in user:
                return "I don't know from the saved papers: nothing I found covers that."
            return f"(offline demo answer) {q}"
        body = _field(user, "SOURCES")
        sents = [s for s in _sentences(body) if words(s) & words(q)] or _sentences(body)
        return f"{(sents[0] if sents else sources[0][1])} [1]"

    if task == "grounded":
        return json.dumps({"grounded": True, "unsupported": []})

    if task == "judge":
        ref = words(_field(user, "REFERENCE"))
        ans = words(_field(user, "ANSWER"))
        overlap = len(ref & ans) / max(len(ref), 1)
        score = 1 + round(4 * min(overlap * 1.5, 1.0))
        return json.dumps({"correctness": score, "groundedness": score, "reasoning": f"word overlap {overlap:.2f}"})

    return "OK"
