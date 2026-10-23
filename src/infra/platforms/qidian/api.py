from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import quote

import httpx
from bs4 import BeautifulSoup

from infra.core.errors import UpstreamError
from infra.core.network import default_client
from infra.core.validation import require_identifier, require_text
from infra.platforms.base import PlatformAdapter

SEARCH_URL = "https://m.qidian.com/search?kw={keyword}"
BOOK_URL = "https://m.qidian.com/book/{book_id}/"
CATALOG_URL = "https://m.qidian.com/book/{book_id}/catalog/"
CHAPTER_URL = "https://m.qidian.com/chapter/{book_id}/{chapter_id}/"
RANK_URL = "https://m.qidian.com/rank/{rank_type}/"

DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def _abs_url(value: str) -> str:
    if value.startswith("//"):
        return "https:" + value
    return value


def _parse_word_count(raw: Any) -> int:
    if not raw:
        return 0
    text = str(raw)
    m = re.search(r"([\d.]+)\s*万\s*字", text)
    if m:
        try:
            return int(float(m.group(1)) * 10000)
        except ValueError:
            return 0
    m = re.search(r"([\d,]+)\s*字", text)
    if m:
        try:
            return int(m.group(1).replace(",", ""))
        except ValueError:
            return 0
    return 0


def _status_from_zh(text: str) -> str:
    t = (text or "").strip()
    if "完结" in t or "完本" in t:
        return "complete"
    if "连载" in t:
        return "ongoing"
    return "ongoing"


class QidianAdapter(PlatformAdapter):
    """起点中文网适配器。

    走 `m.qidian.com` 移动站；`www.qidian.com` web 站有 Tencent probe.js 风控（202 + JS 挑战）。
    """

    name = "qidian"

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client or default_client(headers={"User-Agent": DESKTOP_UA}, follow_redirects=True)

    async def ping(self) -> bool:
        try:
            resp = await self._client.get("https://m.qidian.com/")
            resp.raise_for_status()
            return "qidian" in resp.text
        except httpx.HTTPError:
            return False

    async def search(self, keyword: str, page_index: int = 0, page_count: int = 10) -> list[dict[str, Any]]:
        keyword = require_text(keyword, "keyword", max_length=200)
        url = SEARCH_URL.format(keyword=quote(keyword))
        try:
            resp = await self._client.get(url)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise UpstreamError(f"qidian search failed: {exc}") from exc

        records: list[dict] = []
        for script in re.finditer(r"<script[^>]*>(.*?)</script>", resp.text, re.DOTALL):
            body = script.group(1).strip()
            if '"bookInfo"' not in body:
                continue
            start = body.find("{")
            if start < 0:
                continue
            for candidate in (body[start:], body):
                try:
                    parsed = json.loads(candidate)
                except json.JSONDecodeError:
                    continue
                try:
                    records = parsed["pageContext"]["pageProps"]["pageData"]["bookInfo"]["records"]
                except (KeyError, TypeError):
                    continue
                break
            if records:
                break

        books = []
        for r in records:
            bid = r.get("bid") or r.get("cbid")
            title = (r.get("bName") or "").strip()
            if not bid or not title:
                continue
            books.append(
                {
                    "book_id": str(bid),
                    "book_name": title,
                    "author": (r.get("bAuth") or "").strip(),
                    "abstract": (r.get("desc") or "").strip(),
                    "cover": _abs_url(r.get("imgUrl") or ""),
                    "word_count": _parse_word_count(r.get("cnt") or ""),
                    "status": _status_from_zh(r.get("state") or ""),
                    "category": (r.get("subCateName") or r.get("cat") or "").strip(),
                }
            )
        return books

    async def book(self, book_id: str) -> dict[str, Any]:
        book_id = require_identifier(book_id, "book_id")
        try:
            resp = await self._client.get(BOOK_URL.format(book_id=book_id))
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise UpstreamError(f"qidian book failed: {exc}") from exc

        soup = BeautifulSoup(resp.text, "html.parser")
        h1 = soup.find("h1")
        author_el = soup.select_one("[class*='authorName']")

        return {
            "book_id": book_id,
            "book_name": h1.get_text(strip=True) if h1 else "",
            "author": author_el.get_text(strip=True) if author_el else "",
        }

    async def catalog(self, book_id: str) -> list[dict[str, Any]]:
        book_id = require_identifier(book_id, "book_id")
        try:
            resp = await self._client.get(CATALOG_URL.format(book_id=book_id))
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise UpstreamError(f"qidian catalog failed: {exc}") from exc

        soup = BeautifulSoup(resp.text, "html.parser")
        chapters = []
        seen = set()
        for a in soup.select("a[href*='/chapter/']"):
            match = re.search(r"/chapter/(\d+)/(\d+)/", a.get("href", ""))
            if not match:
                continue
            chapter_id = match.group(2)
            if chapter_id in seen:
                continue
            seen.add(chapter_id)
            chapters.append({"chapter_id": chapter_id, "title": a.get_text(strip=True)})
        return chapters

    async def rank(self, rank_type: str = "", page: int = 1) -> list[dict[str, Any]]:
        rank_type = require_identifier(rank_type, "rank_type") if rank_type else ""
        url = RANK_URL.format(rank_type=rank_type) if rank_type else "https://m.qidian.com/rank/"
        params = {"pageNum": page} if page > 1 else None
        try:
            resp = await self._client.get(url, params=params)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise UpstreamError(f"qidian rank failed: {exc}") from exc

        soup = BeautifulSoup(resp.text, "html.parser")
        books = []
        seen = set()
        for a in soup.select("a[href*='/book/']"):
            match = re.search(r"/book/(\d+)", a.get("href", ""))
            if not match:
                continue
            book_id = match.group(1)
            if book_id in seen:
                continue
            seen.add(book_id)
            name = re.sub(r"(最新章节在线阅读|最新章节|在线阅读)$", "", a.get("title") or "").strip()
            books.append({"book_id": book_id, "book_name": name})
        return books

    async def chapter(self, book_id: str, chapter_id: str) -> dict[str, Any]:
        book_id = require_identifier(book_id, "book_id")
        chapter_id = require_identifier(chapter_id, "chapter_id")
        try:
            resp = await self._client.get(CHAPTER_URL.format(book_id=book_id, chapter_id=chapter_id))
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise UpstreamError(f"qidian chapter failed: {exc}") from exc

        soup = BeautifulSoup(resp.text, "html.parser")
        main = soup.select_one("main.content")
        paragraphs = [p.get_text("\n", strip=True) for p in (main.find_all("p") if main else [])]
        return {
            "book_id": book_id,
            "chapter_id": chapter_id,
            "content": "\n".join(p for p in paragraphs if p),
        }
