"""规则引擎与源规则测试（全部离线，用假客户端）。"""

from __future__ import annotations

import base64
import dataclasses
import json
import pathlib

import httpx
import pytest

from infra.core.errors import InvalidParamsError, UpstreamError
from infra.platforms.comics import Comics
from infra.platforms.rules.engine import RuleEngine, RuleEngineError
from infra.platforms.rules.model import ComicSource
from infra.platforms.rules.sources import SOURCE_NAMES, load_all, load_source


def _html_rule() -> ComicSource:
    """HTML 源规则样本（含 base64_html）；原 jmcomic 规则已改走 App API。"""
    path = pathlib.Path(__file__).parent / "fixtures" / "jmcomic_rule.json"
    return ComicSource.from_dict(json.loads(path.read_text(encoding="utf-8")))


class FakeResponse:
    def __init__(self, text: str = "", json_data=None, status_code: int = 200, headers=None):
        if not text and json_data is not None:
            text = json.dumps(json_data)
        self.text = text
        self.content = text.encode("utf-8")
        self.status_code = status_code
        self.headers = headers or {}
        self._json = json_data

    def json(self):
        if self._json is None:
            raise ValueError("no json")
        return self._json


class FakeClient:
    def __init__(self, routes):
        self.routes = routes
        self.calls: list[tuple[str, str, dict]] = []

    async def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        for prefix, response in self.routes.items():
            if url.startswith(prefix):
                if isinstance(response, Exception):
                    raise response
                return response
        raise AssertionError(f"unexpected url: {url}")

    async def aclose(self):
        return None


def _no_sleep(_seconds):
    return None


def test_builtin_sources_load():
    sources = load_all()

    assert tuple(sources) == SOURCE_NAMES
    for name, source in sources.items():
        assert source.id == name
        assert source.base_urls
        assert source.search is not None
        assert source.detail is not None
    assert "api.mangadex.org" in load_source("mangadex").base_urls[0]
    assert load_source("ehentai").rate_limit == 5.0


def test_engine_json_search_derives_cover_and_url():
    source = load_source("mangadex")
    payload = {
        "data": [
            {
                "id": "abc-123",
                "attributes": {
                    "title": {"en": "Test Manga", "ja": "テスト"},
                    "description": {"en": "about"},
                    "status": "ongoing",
                    "year": 2024,
                    "originalLanguage": "ja",
                    "tags": [{"attributes": {"name": {"en": "Comedy"}}}],
                },
                "relationships": [
                    {"type": "cover_art", "attributes": {"fileName": "cover.jpg"}},
                    {"type": "author", "attributes": {"name": "Someone"}},
                ],
            }
        ]
    }
    client = FakeClient({"https://api.mangadex.org/manga": FakeResponse(json_data=payload)})
    engine = RuleEngine(source, client, sleep=_no_sleep)

    import asyncio

    records = asyncio.run(engine.search("test", page=2))

    assert records[0]["title"] == "Test Manga"
    assert records[0]["tags"] == ["Comedy"]
    assert records[0]["cover"] == "https://uploads.mangadex.org/covers/abc-123/cover.jpg"
    assert records[0]["url"] == "https://mangadex.org/title/abc-123"
    method, url, _kwargs = client.calls[0]
    assert method == "GET"
    assert "title=test" in url
    assert "page" not in url


def test_engine_unwraps_base64_html():
    html = '<div><span id="book-name">测试本</span><span class="pagecount">12</span></div>'
    encoded = base64.b64encode(html.encode()).decode()
    body = f'<script>const html = base64DecodeUtf8("{encoded}");</script>'
    source = _html_rule()
    client = FakeClient({"https://18comic.vip/album/42": FakeResponse(text=body)})
    engine = RuleEngine(source, client, sleep=_no_sleep)

    import asyncio

    record = asyncio.run(engine.detail("42"))

    assert record["title"] == "测试本"
    assert record["pages"] == "12"


def test_engine_falls_back_to_next_domain():
    source = _html_rule()
    html = '<div><span id="book-name">回退成功</span></div>'
    client = FakeClient(
        {
            "https://18comic.vip": httpx.ConnectError("boom"),
            "https://18comic.org/album/7": FakeResponse(text=html),
        }
    )
    engine = RuleEngine(source, client, sleep=_no_sleep)

    import asyncio

    record = asyncio.run(engine.detail("7"))

    assert record["title"] == "回退成功"


def test_engine_all_domains_fail():
    source = dataclasses.replace(_html_rule(), base_urls=("https://a.test", "https://b.test"))
    client = FakeClient({"https://a.test": httpx.ConnectError("a"), "https://b.test": httpx.ConnectError("b")})
    engine = RuleEngine(source, client, sleep=_no_sleep)

    import asyncio

    with pytest.raises(RuleEngineError):
        asyncio.run(engine.detail("1"))


def test_engine_detail_requires_rule():
    source = dataclasses.replace(load_source("mangadex"), detail=None)
    engine = RuleEngine(source, FakeClient({}), sleep=_no_sleep)

    import asyncio

    with pytest.raises(RuleEngineError):
        asyncio.run(engine.detail("x"))


def test_comics_search_aggregates_and_collects_errors():
    from infra.platforms.rules.model import ComicSource

    good = ComicSource.from_dict(
        {
            "id": "good",
            "name": "Good",
            "base_urls": ["https://good.test"],
            "rate_limit": 0,
            "search": {
                "request": {"url": "/search?q={keyword}"},
                "list": "li.item",
                "fields": {
                    "id": "@css:a@href##.*/c/(\\d+).*##$1",
                    "title": "@css:.name",
                },
                "derive": {"url": "https://good.test/c/{id}"},
            },
        }
    )
    bad = ComicSource.from_dict(
        {
            "id": "bad",
            "name": "Bad",
            "base_urls": ["https://bad.test"],
            "rate_limit": 0,
            "search": {"request": {"url": "/s?q={keyword}"}, "list": "li"},
        }
    )
    html = '<ul><li class="item"><a href="/c/9"><span class="name">漫画九</span></a></li></ul>'
    client = FakeClient(
        {
            "https://good.test/search": FakeResponse(text=html),
            "https://bad.test/s": FakeResponse(text="<ul></ul>"),
        }
    )
    comics = Comics({"good": good, "bad": bad}, client=client)

    import asyncio

    result = asyncio.run(comics.search("九"))

    assert result["schema_version"] == "1.0"
    assert result["kind"] == "comic"
    assert [item["title"] for item in result["items"]] == ["漫画九"]
    assert result["items"][0]["platform"] == "good"
    assert result["items"][0]["url"] == "https://good.test/c/9"
    assert result["errors"] == []


def test_comics_rejects_unknown_platform():
    comics = Comics({"mangadex": load_source("mangadex")}, client=FakeClient({}))

    import asyncio

    with pytest.raises(InvalidParamsError):
        asyncio.run(comics.detail("unknown", "1"))


def test_comics_detail_wraps_upstream_error():
    source = dataclasses.replace(
        load_source("nhentai"),
        base_urls=("https://n.test",),
        rate_limit=0,
    )
    client = FakeClient({"https://n.test/api/v2/galleries/5": httpx.ConnectError("x")})
    comics = Comics({"nhentai": source}, client=client)

    import asyncio

    with pytest.raises(UpstreamError):
        asyncio.run(comics.detail("nhentai", "5"))


def test_comics_rejects_bad_params():
    comics = Comics(client=FakeClient({}))

    import asyncio

    with pytest.raises(InvalidParamsError):
        asyncio.run(comics.search("  "))

    with pytest.raises(InvalidParamsError):
        asyncio.run(comics.search("ok", page=0))


def test_sources_json_is_valid():
    from importlib.resources import files

    package = files("infra.platforms.rules.sources")
    for name in SOURCE_NAMES:
        payload = json.loads((package / f"{name}.json").read_text(encoding="utf-8"))
        assert payload["id"] == name
