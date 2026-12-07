from app.pipeline.dedup import normalize_url, url_hash


def test_strips_tracking_params_www_and_trailing_slash():
    a = "http://www.Example.com/news/chip-story/?utm_source=rss&utm_medium=feed&id=7#comments"
    b = "https://example.com/news/chip-story?id=7"
    assert normalize_url(a) == normalize_url(b) == "https://example.com/news/chip-story?id=7"


def test_keeps_meaningful_query_params_in_stable_order():
    assert normalize_url("https://x.com/a?b=2&a=1") == normalize_url("https://x.com/a?a=1&b=2")
    assert normalize_url("https://x.com/a?p=1") != normalize_url("https://x.com/a?p=2")


def test_hash_matches_for_equivalent_urls():
    assert url_hash("https://www.x.com/a/?fbclid=zzz") == url_hash("https://x.com/a")
