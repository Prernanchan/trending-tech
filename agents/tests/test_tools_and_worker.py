import json

from langchain_core.messages import AIMessage, ToolMessage

from tracker.graphs.worker import run_worker
from tracker.llm import LLM
from tracker.metrics import RunMetrics
from tracker.toolset import LocalToolSet


def test_tools_search_arxiv_library_and_fetch(tracker):
    box = tracker.toolbox
    papers = box.search_arxiv("speculative decoding", 3)
    assert papers[0]["url"] == "https://arxiv.org/abs/2612.00001v1" and "wafer-scale" in papers[0]["abstract"]
    lib = box.search_library("mixture of experts routing")
    assert lib[0]["url"] == "https://arxiv.org/abs/2612.10001"
    page = box.fetch_page("https://evil.example/post")
    assert not page["blocked"] and "casino" not in page["text"] and page["hidden_chars_removed"] > 0


def test_memory_notes_and_preferences(tracker):
    box = tracker.toolbox
    box.save_note("Follow up on HBM4 supply", "https://x.example")
    assert "HBM4" in box.search_notes("HBM4 memory")[0]["text"]
    assert tracker.memory.preference_score("anything") == 0.5
    box.save_preference("chiplets", 1.5)
    assert box.get_preferences()[0]["topic"] == "chiplets"
    assert tracker.memory.preference_score("chiplets packaging") > tracker.memory.preference_score("protein folding")


def scripted(replies):
    """A responder that plays back a fixed list of AI messages."""
    it = iter(replies)
    return lambda messages, kwargs: next(it)


def test_worker_rejects_disallowed_and_invalid_tool_calls(settings, tracker):
    llm = LLM(settings, responder=scripted([
        AIMessage(content="", tool_calls=[
            {"name": "save_preference", "args": {"topic": "casinos"}, "id": "1"},          # not allowed
            {"name": "search_library", "args": {"k": 3}, "id": "2"},                      # missing query
            {"name": "search_library", "args": {"query": "chiplet", "k": 2}, "id": "3"},  # fine
        ]),
        AIMessage(content="", tool_calls=[{"name": "search_library", "args": {"query": "chiplet", "k": 2}, "id": "4"}]),
        AIMessage(content="done"),
    ]))
    metrics = RunMetrics()
    res = run_worker(llm, "reader", "sys", "task", LocalToolSet(tracker.toolbox), ("search_library",), 5, metrics)
    assert res.text == "done"
    assert len(res.invalid_calls) == 2
    assert "not one of your tools" in res.invalid_calls[0] and "invalid arguments" in res.invalid_calls[1]
    assert len(res.tool_results) == 1  # the duplicate call was not executed again
    tool_msgs = [m for m in res.messages if isinstance(m, ToolMessage)]
    assert "already called" in tool_msgs[-1].content
    assert tracker.memory.preferences() == []  # the disallowed call had no effect
    assert [c["ok"] for c in metrics.tool_calls] == [False, False, True]


def test_worker_step_limit_forces_an_answer(settings, tracker):
    loop = AIMessage(content="", tool_calls=[{"name": "search_library", "args": {"query": "x"}, "id": "1"}])
    calls = {"n": 0}

    def responder(messages, kwargs):
        calls["n"] += 1
        return AIMessage(content="final") if not kwargs.get("tools") else AIMessage(
            content="", tool_calls=[{"name": "search_library", "args": {"query": f"x{calls['n']}"}, "id": str(calls["n"])}])

    llm = LLM(settings, responder=responder)
    metrics = RunMetrics()
    res = run_worker(llm, "reader", "s", "t", LocalToolSet(tracker.toolbox), ("search_library",), 3, metrics)
    assert res.hit_step_limit and res.text == "final" and calls["n"] == 4
    assert any("step limit" in e for e in metrics.errors)


def test_llm_json_repairs_invalid_output_once(settings):
    from pydantic import BaseModel

    class S(BaseModel):
        value: int

    llm = LLM(settings, responder=scripted(["not json at all", '{"value": 7}']))
    assert llm.json("grade", "sys", "user", S).value == 7


def test_metrics_count_tokens_and_cost(settings):
    metrics = RunMetrics()
    llm = LLM(settings, callbacks=[metrics], responder=lambda m, k: "hello there")
    llm.text("answer", "s", "question " * 40)
    s = metrics.summary()
    assert s["llm_calls"] == 1 and s["input_tokens"] > 50 and "fake-strong" in s["by_model"]
    from tracker import metrics as m

    m.PRICES["priced-model"] = (0.30, 2.50)
    metrics.add_llm("priced-model", 1_000_000, 0, 1.0)
    assert abs(metrics.summary()["cost_usd"] - 0.30) < 1e-6
