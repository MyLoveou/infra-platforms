from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

from infra.core.errors import UpstreamError
from infra.core.network import default_client
from infra.core.validation import require_identifier, require_text
from infra.platforms.base import PlatformAdapter

BASE_URL = "https://www.pixiv.net"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


class PixivAdapter(PlatformAdapter):
    """Pixiv 适配器。

    走 www.pixiv.net 的 /ajax/ JSON 接口（无需额外签名），搜索与详情通常需要登录后的
    PHPSESSID cookie（构造时传入）。中国大陆网络需代理访问。
    """

    name = "pixiv"

    def __init__(self, client: httpx.AsyncClient | None = None, cookie: str = "") -> None:
        headers = {"User-Agent": USER_AGENT, "Referer": BASE_URL + "/"}
        if cookie:
            headers["Cookie"] = cookie
        self._client = client or default_client(headers=headers, follow_redirects=True)

    async def ping(self) -> bool:
        try:
            resp = await self._client.get(BASE_URL + "/ajax/search/novels/test")
            resp.raise_for_status()
            return True
        except httpx.HTTPError:
            return False

    async def _get(self, path: str) -> dict:
        try:
            resp = await self._client.get(BASE_URL + path)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise UpstreamError(f"pixiv {path} failed: {exc}") from exc
        try:
            data = resp.json()
        except ValueError as exc:
            raise UpstreamError("pixiv returned non-JSON response") from exc
        if data.get("error"):
            raise UpstreamError(f"pixiv error: {data.get('message')}")
        return data.get("body") or {}

    async def search_novels(self, keyword: str, page: int = 1) -> list[dict[str, Any]]:
        keyword = require_text(keyword, "keyword", max_length=200)
        body = await self._get(f"/ajax/search/novels/{quote(keyword)}?p={page}")
        items = (body.get("novel") or {}).get("data", [])
        return [
            {
                "id": str(n.get("id") or ""),
                "title": n.get("title"),
                "description": n.get("description"),
                "author": n.get("userName"),
                "author_id": str(n.get("userId") or ""),
                "text_count": n.get("textCount"),
                "bookmark_count": n.get("bookmarkCount"),
                "tags": n.get("tags", []),
            }
            for n in items
        ]

    async def search_artworks(self, keyword: str, page: int = 1) -> list[dict[str, Any]]:
        keyword = require_text(keyword, "keyword", max_length=200)
        body = await self._get(f"/ajax/search/artworks/{quote(keyword)}?p={page}")
        items = (body.get("illustManga") or {}).get("data", [])
        return [
            {
                "id": str(a.get("id") or ""),
                "title": a.get("title"),
                "type": a.get("illustType"),
                "description": a.get("description"),
                "thumbnail": a.get("url"),
                "author": a.get("userName"),
                "author_id": str(a.get("userId") or ""),
                "page_count": a.get("pageCount"),
                "tags": a.get("tags", []),
            }
            for a in items
            if not a.get("isAdContainer")
        ]

    async def novel(self, novel_id: str) -> dict[str, Any]:
        return await self._get(f"/ajax/novel/{require_identifier(novel_id, 'novel_id')}")

    async def artwork(self, artwork_id: str) -> dict[str, Any]:
        return await self._get(f"/ajax/illust/{require_identifier(artwork_id, 'artwork_id')}")
