"""外部规则（阅读 / 异次元）转换测试。"""

from __future__ import annotations

import pytest

from infra.platforms.rules.legado import convert, translate_rule
from infra.platforms.rules.yidong import YidongError, convert_source


def test_translate_step_chain_to_css():
    rule, warnings = translate_rule("class.item.0@tag.a.0@href")

    assert rule == "@css:.item > a@href"
    assert warnings


def test_translate_keeps_css_json_and_regex():
    assert translate_rule("@css:div.list > li@text") == ("@css:div.list > li@text", [])
    assert translate_rule("@json:$.data[*].name") == ("@json:$.data[*].name", [])
    assert translate_rule("@css:.x@text##\\s+##") == ("@css:.x@text##\\s+##", [])


def test_translate_rejects_unsupported():
    rule, warnings = translate_rule("@js:result")
    assert rule == ""
    assert warnings

    rule, warnings = translate_rule("@XPath://div")
    assert rule == ""

    rule, warnings = translate_rule("@css:a@text && @css:b@text")
    assert rule == ""
    assert "连接符" in warnings[0]


def test_convert_legado_source():
    payload = {
        "bookSourceUrl": "https://m.test/",
        "bookSourceName": "M 站",
        "searchUrl": "/search?key={{key}}&page={{page}}",
        "ruleSearch": {
            "bookList": "class.item",
            "name": "class.item.0@tag.a.0@text",
            "author": "class.author.0@text",
            "coverUrl": "class.item.0@tag.img.0@src",
            "bookUrl": "class.item.0@tag.a.0@href",
        },
        "ruleBookInfo": {"name": "tag.h1@text", "intro": "id.intro@text"},
    }

    result = convert(payload)

    assert result.source.id == "m-test"
    assert result.source.search is not None
    assert result.source.search.request.url.startswith("/search")
    assert result.source.search.fields["title"] == "@css:.item > a@text"
    assert result.source.search.fields["url"] == "@css:.item > a@href"
    assert result.source.detail is not None
    assert result.source.detail.fields["title"] == "@css:h1@text"


def test_convert_rejects_non_url():
    with pytest.raises(ValueError):
        convert({"bookSourceUrl": "not-a-url", "bookSourceName": "x"})


def test_convert_yidong_source():
    payload = {
        "bookSourceName": "YC",
        "bookSourceUrl": "https://api.yc.test/comic/",
        "ruleSearchUrl": "https://api.yc.test/view?id={$.id}&key=searchKey&page=searchPage",
        "ruleSearchList": "$.items",
        "ruleSearchName": "$.name",
        "ruleSearchNoteUrl": "$.url",
        "ruleBookName": "$.data.name",
        "ruleChapterList": "$.chapters",
    }

    result = convert_source(payload)

    assert result.source.base_urls == ("https://api.yc.test/comic",)
    assert result.source.search is not None
    assert "id={id}" in result.source.search.request.url
    assert "key={keyword}" in result.source.search.request.url
    assert "page={page}" in result.source.search.request.url
    assert result.warnings


def test_convert_yidong_rejects_encrypted():
    with pytest.raises(YidongError):
        convert_source({"bookSourceUrl": "https://x.test", "ruleChapterList": ":_H006_abc"})
