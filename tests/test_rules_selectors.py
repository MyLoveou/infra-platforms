"""规则选择器测试。"""

from bs4 import BeautifulSoup

from infra.platforms.rules.selectors import (
    evaluate,
    evaluate_one,
    join_values,
    unique,
)

HTML = """
<html><body>
  <div class="item">
    <a href="/album/123" data-title="标题A"><span class="name">标题A</span></a>
    <img data-original="https://cdn.test/1.jpg">
    <span class="tag">标签1</span>
    <span class="tag">标签2</span>
  </div>
  <div class="item">
    <a href="/album/456"><span class="name">标题B</span></a>
  </div>
</body></html>
"""


def _doc() -> BeautifulSoup:
    return BeautifulSoup(HTML, "html.parser")


def test_css_text_and_attribute():
    doc = _doc()

    assert evaluate_one("@css:.name", doc=doc) == "标题A"
    assert evaluate_one("@css:a@href", doc=doc) == "/album/123"
    assert evaluate("@css:.tag", doc=doc) == ["标签1", "标签2"]
    assert evaluate_one("@css:img@data-original", doc=doc) == "https://cdn.test/1.jpg"


def test_css_html_keeps_markup():
    doc = _doc()

    assert "标题A" in evaluate_one("@css:.name@html", doc=doc)


def test_default_prefix_is_css():
    doc = _doc()

    assert evaluate_one(".name", doc=doc) == "标题A"


def test_regex_replacement_chain():
    doc = _doc()

    assert evaluate_one("@css:a@href##/album/(\\d+)##$1", doc=doc) == "123"


def test_json_path_with_index_and_wildcard():
    data = {
        "data": {
            "list": [
                {"id": "1", "tags": ["a", "b"]},
                {"id": "2", "tags": ["c"]},
            ]
        }
    }

    assert evaluate_one("@json:$.data.list[0].id", data=data) == "1"
    assert evaluate("@json:$.data.list[*].id", data=data) == ["1", "2"]
    assert evaluate("@json:$.data.list[1].tags[*]", data=data) == ["c"]


def test_json_path_missing_returns_empty():
    assert evaluate("@json:$.nope.deep", data={}) == []
    assert evaluate_one("@json:$.a", data=None) == ""


def test_empty_rule_and_no_hit():
    assert evaluate("") == []
    assert evaluate("@css:.nothing", doc=_doc()) == []


def test_join_and_unique_helpers():
    assert join_values(["a", "b", "a", ""]) == "a, b"
    assert unique(["x", "", "x", "y"]) == ["x", "y"]
