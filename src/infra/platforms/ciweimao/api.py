from __future__ import annotations

import base64
import hashlib
import json
import os
import random
import re
from typing import Any
from urllib.parse import quote

import httpx
from bs4 import BeautifulSoup
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from infra.core.errors import UpstreamError
from infra.core.network import default_client
from infra.core.validation import require_identifier, require_text
from infra.platforms.base import PlatformAdapter

_AES_IV = b"\x00" * 16
BASE_URL = "https://app.hbooker.com"
USER_AGENT = "Android com.kuangxiangciweimao.novel"

BOOK_URL = "https://www.ciweimao.com/book/{book_id}"
CATALOG_URL = "https://www.ciweimao.com/chapter-list/{book_id}/book_detail"
SEARCH_WEB_URL = "https://www.ciweimao.com/get-search-book-list/0-0-0-0-0-0/{category}/{keyword}/{page}"
DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def _decrypt(encrypted: str, aes_key: bytes) -> dict:
    data = base64.b64decode(encrypted)
    dec = Cipher(algorithms.AES(aes_key), modes.CBC(_AES_IV)).decryptor()
    padded = dec.update(data) + dec.finalize()
    unpadder = padding.PKCS7(128).unpadder()
    return json.loads(unpadder.update(padded) + unpadder.finalize())


def _abs_url(value: str) -> str:
    if value.startswith("//"):
        return "https:" + value
    return value


class CiweimaoAdapter(PlatformAdapter):
    """刺猬猫适配器。

    搜索 / 书籍信息走 APP API（app.hbooker.com，AES 加密，需登录）；
    目录走公开网页（免登录）。正文未实现。
    """

    name = "ciweimao"

    def __init__(self, client: httpx.AsyncClient | None = None, api_key: str | None = None) -> None:
        self._client = client or default_client(headers={"User-Agent": DESKTOP_UA}, follow_redirects=True)
        self._api_key = api_key or os.environ.get("CIWEIMAO_API_KEY", "")
        self._aes_key = hashlib.sha256(self._api_key.encode()).digest() if self._api_key else b""
        self._device_token = f"ciweimao_{random.SystemRandom().randint(10**14, 10**15 - 1)}"
        self._login_token = ""
        self._account = ""

    async def ping(self) -> bool:
        try:
            resp = await self._client.get("https://www.ciweimao.com/")
            resp.raise_for_status()
            return "ciweimao" in resp.text
        except httpx.HTTPError:
            return False

    async def _post(self, endpoint: str, data: dict, with_login: bool = True) -> dict:
        if not self._api_key:
            raise UpstreamError(
                "ciweimao api key not configured; set CIWEIMAO_API_KEY or [ciweimao].api_key"
            )
        form = dict(data)
        form.setdefault("device_token", self._device_token)
        form.setdefault("app_version", "2.9.319")
        if with_login:
            if self._login_token:
                form["login_token"] = self._login_token
            if self._account:
                form["account"] = self._account
        try:
            resp = await self._client.post(
                BASE_URL + endpoint,
                data=form,
                headers={"User-Agent": USER_AGENT, "Content-Type": "application/x-www-form-urlencoded"},
            )
            resp.raise_for_status()
            result = _decrypt(resp.text, self._aes_key)
        except httpx.HTTPError as exc:
            raise UpstreamError(f"ciweimao {endpoint} failed: {exc}") from exc
        except Exception as exc:
            raise UpstreamError(f"ciweimao {endpoint} returned an invalid response") from exc
        if result.get("code") != "100000":
            raise UpstreamError(f"ciweimao {endpoint} failed: {result.get('code')} {result.get('tip')}")
        return result

    async def login(self, username: str, password: str) -> None:
        result = await self._post("/signup/login", {"login_name": username, "passwd": password}, with_login=False)
        data = result.get("data") or {}
        self._login_token = data.get("login_token", "")
        self._account = (data.get("reader_info") or {}).get("account", "")

    async def search(self, keyword: str, page: int = 1) -> list[dict[str, Any]]:
        """搜索（网页接口，免登录）。"""
        keyword = require_text(keyword, "keyword", max_length=200)
        url = SEARCH_WEB_URL.format(category=quote("全部"), keyword=quote(keyword), page=page)
        try:
            resp = await self._client.get(url, headers={"Referer": "https://www.ciweimao.com/"})
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise UpstreamError(f"ciweimao search failed: {exc}") from exc

        soup = BeautifulSoup(resp.text, "html.parser")
        books = []
        for li in soup.select("li[data-book-id]"):
            book_id = li.get("data-book-id")
            title_a = li.select_one(".tit a") or li.select_one("a.cover")
            name = (title_a.get("title") or title_a.get_text(strip=True)) if title_a else ""
            author = ""
            for p in li.select(".cnt > p"):
                if "作者" in p.get_text():
                    a = p.find("a")
                    author = a.get_text(strip=True) if a else ""
                    break
            cover = li.select_one(".cover img")
            desc = li.select_one(".desc")
            books.append(
                {
                    "book_id": str(book_id),
                    "book_name": name.strip(),
                    "author": author,
                    "cover": _abs_url(cover.get("src") or "") if cover else "",
                    "abstract": desc.get_text(strip=True) if desc else "",
                }
            )
        return books

    async def book(self, book_id: str) -> dict[str, Any]:
        book_id = require_identifier(book_id, "book_id")
        try:
            resp = await self._client.get(BOOK_URL.format(book_id=book_id))
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise UpstreamError(f"ciweimao book failed: {exc}") from exc

        soup = BeautifulSoup(resp.text, "html.parser")
        h1 = soup.find("h1")
        intro = soup.select_one("div.book-intro-cnt")
        author = soup.select_one("div.book-info a")
        cover = soup.select_one("div.cover img")
        cover_url = _abs_url(cover.get("data-src") or cover.get("src") or "") if cover else ""

        word_count = 0
        m = re.search(r"总字数[：:]\s*<b>(\d+)</b>", resp.text)
        if not m:
            m = re.search(r"完成字数[：:]\s*<i>(\d+)</i>", resp.text)
        if m:
            word_count = int(m.group(1))

        status = ""
        m = re.search(r'class="update-state"[^>]*>([^<]+)<', resp.text)
        if m:
            state_text = m.group(1)
            if "完结" in state_text or "全文完" in state_text:
                status = "complete"
            elif "连载" in state_text:
                status = "ongoing"

        return {
            "book_id": book_id,
            "book_name": h1.get_text(strip=True) if h1 else "",
            "author": author.get_text(strip=True) if author else "",
            "intro": intro.get_text(strip=True) if intro else "",
            "cover": cover_url,
            "word_count": word_count,
            "status": status,
        }

    async def catalog_api(self, book_id: str) -> list[dict[str, Any]]:
        """目录（APP API，分卷 + 章节，需登录）。"""
        book_id = require_identifier(book_id, "book_id")
        div_result = await self._post("/book/get_division_list", {"book_id": book_id})
        divisions = (div_result.get("data") or {}).get("division_list", [])
        chapters = []
        for div in divisions:
            division_id = div.get("division_id")
            division_name = div.get("division_name")
            ch_result = await self._post(
                "/chapter/get_updated_chapter_by_division_id", {"division_id": division_id}
            )
            for ch in (ch_result.get("data") or {}).get("chapter_list", []):
                if ch.get("is_valid") != "1":
                    continue
                chapters.append(
                    {
                        "chapter_id": ch.get("chapter_id"),
                        "title": ch.get("chapter_title"),
                        "index": ch.get("chapter_index"),
                        "word_count": ch.get("word_count"),
                        "is_paid": ch.get("is_paid"),
                        "division": division_name,
                    }
                )
        return chapters

    async def catalog(self, book_id: str) -> list[dict[str, Any]]:
        book_id = require_identifier(book_id, "book_id")
        try:
            resp = await self._client.get(CATALOG_URL.format(book_id=book_id))
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise UpstreamError(f"ciweimao catalog failed: {exc}") from exc

        soup = BeautifulSoup(resp.text, "html.parser")
        chapters = []
        seen = set()
        for a in soup.select("a[href*='/chapter/']"):
            match = re.search(r"/chapter/(\d+)", a.get("href", ""))
            if not match:
                continue
            chapter_id = match.group(1)
            if chapter_id in seen:
                continue
            seen.add(chapter_id)
            chapters.append({"chapter_id": chapter_id, "title": a.get_text(strip=True)})
        return chapters
