import pytest

from app.pipeline.topics import classify


@pytest.mark.parametrize(
    "title, expected",
    [
        ("OpenAI releases a new reasoning model", "ai"),
        ("New AI-powered search launches today", "ai"),
        ("TSMC begins 2nm mass production", "semiconductor"),
        ("Nvidia Blackwell GPUs power new LLM training cluster", "both"),
        ("Samsung expands HBM3e output", "semiconductor"),
    ],
)
def test_classifies_topics(title, expected):
    category, keywords = classify(title, "", "ai", require_match=True)
    assert category == expected
    assert keywords


@pytest.mark.parametrize(
    "title",
    [
        "Best budget headphones of the year",
        "Silicon Valley startup raises funding for pet food delivery",
        "Said the chair of the committee",  # 'ai' inside a word must not match
    ],
)
def test_off_topic_is_rejected_when_filter_required(title):
    category, _ = classify(title, "", "semiconductor", require_match=True)
    assert category is None


def test_unfiltered_source_falls_back_to_source_category():
    category, keywords = classify("A study of attention mechanisms", "", "ai", require_match=False)
    assert category == "ai"
    assert keywords == []
