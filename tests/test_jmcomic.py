"""禁漫 App API 适配器测试（离线，用 MockTransport 造加密响应）。"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import httpx
import pytest

from infra.core.errors import UpstreamError
from infra.platforms.jmcomic.api import (
    TOKEN_SECRET,
    JmComicAdapter,
    build_token,
    decrypt_payload,
    encrypt_payload,
)

TS = 1_700_000_000


def _response(payload: dict[str, Any], ts: int = TS) -> httpx.Response:
    body = {"code": 200, "data": encrypt_payload(json.dumps(payload), ts)}
    return httpx.Response(200, json=body)


def _adapter(handler: Any, *, domains: tuple[str, ...] = ("a.example", "b.example")) -> JmComicAdapter:
    return JmComicAdapter(
        domains=domains,
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        clock=lambda: TS,
        rate_limit=0,
    )


def test_build_token_is_md5_of_ts_and_secret() -> None:
    token, tokenparam = build_token(TS)
    assert token == hashlib.md5(f"{TS}{TOKEN_SECRET}".encode()).hexdigest()
    assert tokenparam.startswith(f"{TS},")


def test_encrypt_decrypt_roundtrip() -> None:
    text = json.dumps({"hello": "世界"}, ensure_ascii=False)
    assert decrypt_payload(encrypt_payload(text, TS), TS) == text


def test_search_decodes_items() -> None:
    payload = {
        "search_query": "kw",
        "total": 1,
        "content": [
            {
                "id": 123,
                "name": "Album A",
                "author": "Author A",
                "description": "desc",
                "image": "https://cdn/x.jpg",
                "category": {"title": "同人"},
                "category_sub": None,
                "update_at": "2025-01-01",
            }
        ],
    }

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/search/photos"
        assert request.url.params["search_query"] == "kw"
        assert request.headers["tokenparam"].startswith(f"{TS},")
        return _response(payload)

    async def run() -> list[dict[str, Any]]:
        adapter = _adapter(handler)
        try:
            return await adapter.search("kw")
        finally:
            await adapter.aclose()

    import asyncio

    rows = asyncio.run(run())
    assert rows[0]["id"] == "123"
    assert rows[0]["title"] == "Album A"
    assert rows[0]["url"] == "https://18comic.vip/album/123/"


def test_search_falls_back_to_second_domain() -> None:
    payload = {"content": []}
    seen: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        if request.url.host == "a.example":
            return httpx.Response(503)
        return _response(payload)

    async def run() -> list[dict[str, Any]]:
        adapter = _adapter(handler)
        try:
            return await adapter.search("kw")
        finally:
            await adapter.aclose()

    import asyncio

    assert asyncio.run(run()) == []
    assert seen == ["a.example", "b.example"]


def test_detail_parses_album_and_chapters() -> None:
    payload = {
        "id": 456,
        "name": "Album B",
        "images": [{"id": "789"}, {"id": "790"}],
        "author": ["A1", "A2"],
        "description": "d",
        "tags": ["中文", "純愛"],
        "total_photos": 42,
        "total_views": 100,
        "likes": 7,
        "comment_total": 3,
        "update_at": "2025-02-02",
    }

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/album"
        assert request.url.params["id"] == "456"
        return _response(payload)

    async def run() -> dict[str, Any]:
        adapter = _adapter(handler)
        try:
            return await adapter.detail("456")
        finally:
            await adapter.aclose()

    import asyncio

    raw = asyncio.run(run())
    assert raw["title"] == "Album B"
    assert raw["author"] == "A1、A2"
    assert raw["chapters"] == ["789", "790"]
    assert raw["pages"] == 42
    assert raw["tags"] == ["中文", "純愛"]


def test_all_domains_failing_raises() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    async def run() -> None:
        adapter = _adapter(handler)
        try:
            with pytest.raises(UpstreamError):
                await adapter.search("kw")
        finally:
            await adapter.aclose()

    import asyncio

    asyncio.run(run())


def test_non_200_code_raises() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"code": 401, "errorMsg": "auth"})

    async def run() -> None:
        adapter = _adapter(handler)
        try:
            with pytest.raises(UpstreamError):
                await adapter.search("kw")
        finally:
            await adapter.aclose()

    import asyncio

    asyncio.run(run())
