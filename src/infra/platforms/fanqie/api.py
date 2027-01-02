from __future__ import annotations

import json
import re
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

import httpx
from bs4 import BeautifulSoup

from infra.core.errors import UpstreamError
from infra.core.network import default_client
from infra.core.validation import require_identifier, require_text
from infra.platforms.base import PlatformAdapter

SEARCH_API = "https://novel.snssdk.com/api/novel/channel/homepage/search/search/v1/"
PAGE_URL = "https://fanqienovel.com/page/{book_id}"
READER_URL = "https://fanqienovel.com/reader/{chapter_id}"
RANK_URL = "https://fanqienovel.com/rank"

MOBILE_UA = "com.ss.android.article.news/7.0.3 (Linux; U; Android 12; zh_CN; Pixel 6)"
DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

_SEARCH_AID = "1967"
_CHARSET_PATH = Path(__file__).parent / "charset.json"
_CODE_RANGES = ((58344, 58715), (58345, 58716))
_SEARCH_CACHE_LIMIT = 512
_UNAVAILABLE_CACHE_LIMIT = 512
_DETAIL_UNAVAILABLE_TTL = 3600


def _load_charset() -> list[list[str]]:
    return json.loads(_CHARSET_PATH.read_text(encoding="utf-8"))


def _decode_text(text: str, charset: list[list[str]]) -> str:
    result: list[str] = []
    for ch in text:
        uni = ord(ch)
        decoded = False
        for mode, (low, high) in enumerate(_CODE_RANGES):
            if low <= uni <= high:
                bias = uni - low
                if 0 <= bias < len(charset[mode]) and charset[mode][bias] != "?":
                    result.append(charset[mode][bias])
                    decoded = True
                    break
        if not decoded:
            result.append(ch)
    return "".join(result)


def _normalize_cover(url: str) -> str:
    """番茄封面地址归一化。

    bytecdn.cn 有防盗链，换到 byteimg.com 可直连；详情页的签约地址只有一天有效期，
    去掉签名参数并统一到无需 Referer 的 p6 CDN 域名，返回长期可用的封面地址。
    """
    url = (url or "").strip()
    if url.startswith("//"):
        url = "https:" + url
    url = re.sub(r"-tt\.bytecdn\.cn", "-novel.byteimg.com", url)
    url = re.sub(r"://p\d+-novel(?:-sign)?\.byteimg\.com", "://p6-novel.byteimg.com", url)
    if re.search(r"[?&](?:x-signature|x-expires)=", url):
        url = url.split("?", 1)[0]
    return url


_COVER_KEYS = ("thumbUrl", "thumbUri")
_COVER_JSON_PATTERN = re.compile(r'"(?:thumbUrl|thumbUri)"\s*:\s*"((?:\\.|[^"\\])*)"')


def _page_cover(html: str) -> str:
    """从详情页内嵌 JSON 取真实封面，不读 img.book-cover-img（那是通用占位图）。"""
    marker = html.find("window.__INITIAL_STATE__")
    if marker != -1:
        start = html.find("{", marker)
        if start != -1:
            try:
                state, _ = json.JSONDecoder().raw_decode(html[start:])
            except ValueError:
                state = None
            page = state.get("page") if isinstance(state, dict) else None
            if isinstance(page, dict):
                for key in _COVER_KEYS:
                    value = page.get(key)
                    if isinstance(value, str) and value.strip():
                        return _normalize_cover(value)
    match = _COVER_JSON_PATTERN.search(html)
    if match is None:
        return ""
    try:
        value = json.loads(f'"{match.group(1)}"')
    except ValueError:
        return ""
    return _normalize_cover(str(value))


class FanqieAdapter(PlatformAdapter):
    """番茄小说适配器。

    搜索走安卓移动端接口（无需 web 的 __ac_signature 签名），正文走公开阅读页 HTML，
    并对番茄的字体混淆字符用 charset 表解码。
    """

    name = "fanqie"

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client or default_client()
        self._charset = _load_charset()
        self._search_cache: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._unavailable: OrderedDict[str, tuple[float, str]] = OrderedDict()

    async def ping(self) -> bool:
        try:
            resp = await self._client.get(
                SEARCH_API,
                params={"device_platform": "android", "aid": _SEARCH_AID, "offset": 0, "q": "测试"},
                headers={"User-Agent": MOBILE_UA},
            )
            resp.raise_for_status()
            return resp.json().get("code") == 0
        except httpx.HTTPError:
            return False

    async def search(self, keyword: str, page_index: int = 0, page_count: int = 10) -> list[dict[str, Any]]:
        keyword = require_text(keyword, "keyword", max_length=200)
        params = {
            "device_platform": "android",
            "parent_enterfrom": "novel_channel_search.tab.",
            "offset": page_index * page_count,
            "aid": _SEARCH_AID,
            "q": keyword,
        }
        try:
            resp = await self._client.get(SEARCH_API, params=params, headers={"User-Agent": MOBILE_UA})
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise UpstreamError(f"fanqie search failed: {exc}") from exc
        try:
            data = resp.json()
        except ValueError as exc:
            raise UpstreamError("fanqie search returned non-JSON response") from exc

        books = []
        for item in (data or {}).get("data", {}).get("ret_data", []):
            book_id = str(item.get("book_id") or "").strip()
            if not book_id:
                continue
            books.append(
                {
                    "book_id": book_id,
                    "book_name": re.sub(r"<[^>]+>", "", str(item.get("title") or "")).strip(),
                    "author": str(item.get("author") or ""),
                    "abstract": str(item.get("abstract") or ""),
                    "cover": _normalize_cover(
                        str(item.get("thumb_url") or item.get("audio_thumb_uri") or "")
                    ),
                    "word_count": item.get("word_number") or item.get("word_count"),
                }
            )
            self._remember_search(book_id, item)
        return books

    def _remember_search(self, book_id: str, raw: dict[str, Any]) -> None:
        self._search_cache[book_id] = raw
        self._search_cache.move_to_end(book_id)
        while len(self._search_cache) > _SEARCH_CACHE_LIMIT:
            self._search_cache.popitem(last=False)

    def _search_cover(self, book_id: str) -> str:
        raw = self._search_cache.get(book_id, {})
        return _normalize_cover(str(raw.get("thumb_url") or raw.get("audio_thumb_uri") or ""))

    def _cached_unavailable(self, book_id: str) -> tuple[float, str] | None:
        cached = self._unavailable.get(book_id)
        if cached is None:
            return None
        if cached[0] <= time.time():
            self._unavailable.pop(book_id, None)
            return None
        self._unavailable.move_to_end(book_id)
        return cached

    def _remember_unavailable(self, book_id: str, reason: str) -> None:
        self._unavailable[book_id] = (time.time() + _DETAIL_UNAVAILABLE_TTL, reason)
        self._unavailable.move_to_end(book_id)
        while len(self._unavailable) > _UNAVAILABLE_CACHE_LIMIT:
            self._unavailable.popitem(last=False)

    def _fallback_book(self, book_id: str, reason: str) -> dict[str, Any]:
        raw = self._search_cache.get(book_id, {})
        title = re.sub(r"<[^>]+>", "", str(raw.get("title") or raw.get("book_name") or "")).strip()
        return {
            "book_id": book_id,
            "book_name": title,
            "author": str(raw.get("author") or ""),
            "intro": str(raw.get("abstract") or ""),
            "cover": self._search_cover(book_id),
            "word_count": raw.get("word_number") or raw.get("word_count") or 0,
            "status": "",
            "chapters": [],
            "detail_available": False,
            "detail_source": "search" if raw else "none",
            "detail_error": reason,
        }

    async def book(self, book_id: str) -> dict[str, Any]:
        book_id = require_identifier(book_id, "book_id")
        cached = self._cached_unavailable(book_id)
        if cached is not None:
            return self._fallback_book(book_id, cached[1])

        try:
            resp = await self._client.get(
                PAGE_URL.format(book_id=book_id), headers={"User-Agent": DESKTOP_UA}
            )
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                self._remember_unavailable(book_id, "pc_page_not_found")
                return self._fallback_book(book_id, "pc_page_not_found")
            raise UpstreamError(f"fanqie book failed: {exc}") from exc
        except httpx.HTTPError as exc:
            raise UpstreamError(f"fanqie book failed: {exc}") from exc

        book = self._parse_book(resp.text, book_id)
        if book["book_name"] or book["chapters"]:
            book["cover"] = self._search_cover(book_id) or book["cover"]
            book["detail_available"] = True
            book["detail_source"] = "pc"
            self._unavailable.pop(book_id, None)
            return book

        self._remember_unavailable(book_id, "pc_page_empty")
        book["cover"] = self._search_cover(book_id) or book["cover"]
        book["detail_available"] = False
        book["detail_source"] = "empty"
        book["detail_error"] = "pc_page_empty"
        return book

    async def chapter(self, chapter_id: str) -> dict[str, Any]:
        chapter_id = require_identifier(chapter_id, "chapter_id")
        try:
            resp = await self._client.get(READER_URL.format(chapter_id=chapter_id), headers={"User-Agent": DESKTOP_UA})
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise UpstreamError(f"fanqie chapter failed: {exc}") from exc

        soup = BeautifulSoup(resp.text, "html.parser")
        body = soup.select_one("div.muye-reader-content") or soup.select_one("div[class*='reader-content']")
        paragraphs = []
        if body is not None:
            for p in body.select("p"):
                text = self._decode(p.get_text("\n", strip=True))
                if text:
                    paragraphs.append(text)
        return {"chapter_id": chapter_id, "content": "\n".join(paragraphs)}

    def page_url(self, book_id: str) -> str:
        return PAGE_URL.format(book_id=require_identifier(book_id, "book_id"))

    def _decode(self, text: str) -> str:
        return _decode_text(text, self._charset)

    async def rank(self) -> list[dict[str, Any]]:
        """榜单（web 排行榜页 HTML，书名需字体解密）。"""
        try:
            resp = await self._client.get(RANK_URL, headers={"User-Agent": DESKTOP_UA})
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise UpstreamError(f"fanqie rank failed: {exc}") from exc

        soup = BeautifulSoup(resp.text, "html.parser")
        books = []
        seen = set()
        for a in soup.select("a[href*='/page/']"):
            match = re.search(r"/page/(\d+)", a.get("href", ""))
            if not match:
                continue
            book_id = match.group(1)
            if book_id in seen:
                continue
            seen.add(book_id)
            books.append({"book_id": book_id, "book_name": self._decode(a.get_text(" ", strip=True))})
        return books

    def _parse_book(self, html: str, book_id: str) -> dict[str, Any]:
        soup = BeautifulSoup(html, "html.parser")
        h1 = soup.find("h1")
        author = soup.find("span", class_="author-name-text")
        intro = soup.find("div", class_="page-abstract-content")

        chapters = []
        for a in soup.select("div.chapter div a"):
            match = re.search(r"/reader/(\d+)", a.get("href", ""))
            if match:
                chapters.append({"chapter_id": match.group(1), "title": self._decode(a.get_text(strip=True))})

        word_count = 0
        m = re.search(r'"wordNumber"\s*:\s*(\d+)', html)
        if m:
            word_count = int(m.group(1))

        status = ""
        m = re.search(r'"creationStatus"\s*:\s*([01])', html)
        if m:
            status = "ongoing" if m.group(1) == "1" else "complete"

        return {
            "book_id": book_id,
            "book_name": self._decode(h1.get_text(strip=True)) if h1 else "",
            "author": self._decode(author.get_text(strip=True)) if author else "",
            "intro": self._decode(intro.get_text(strip=True)) if intro else "",
            "cover": _page_cover(html),
            "word_count": word_count,
            "status": status,
            "chapters": chapters,
        }
