"""禁漫天堂移动端 API 适配器。

禁漫网页版套着 Cloudflare JS 挑战，声明式规则过不去；但 App 的接口只需一个
基于时间戳的 token，响应是 AES-ECB 加密的 JSON，可以纯代码复刻：

    token      = md5(f"{ts}{TOKEN_SECRET}")
    tokenparam = f"{ts},{APP_VERSION}"
    响应         = base64 → AES-256-ECB(md5(f"{ts}{DATA_SECRET}")) → 去 PKCS#7 padding

密钥来自 JMComic-Crawler-Python 的公开实现，站点改版时只需要换域名与版本号。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import time
from collections.abc import Callable
from typing import Any

import httpx

from infra.core.errors import UpstreamError
from infra.platforms.http import build_client

TOKEN_SECRET = "185Hcomic3PAPP7R"
DATA_SECRET = "185Hcomic3PAPP7R"
APP_VERSION = "2.1.15"
ANDROID_UA = (
    "Mozilla/5.0 (Linux; Android 9; V1938CT Build/PQ3A.190705.11211812; wv) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/91.0.4472.114 Safari/537.36"
)
DEFAULT_DOMAINS = (
    "www.cdnutc.club",
    "www.cdnutc.cc",
    "www.cdngwc.net",
    "www.cdngwc.club",
    "www.cdnutc.me",
)
WEB_BASE = "https://18comic.vip"
DEFAULT_IMG_HOST = "https://cdn-msp.18comic.vip"
COVER_TEMPLATE = "{img_host}/media/albums/{album_id}_3x4.jpg"
SETTING_TTL = 6 * 3600
DOMAIN_ENV = "INFRA_JM_DOMAINS"


def _md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def build_token(ts: int, secret: str = TOKEN_SECRET) -> tuple[str, str]:
    """返回 (token, tokenparam)。"""
    return _md5(f"{ts}{secret}"), f"{ts},{APP_VERSION}"


def decrypt_payload(data: str, ts: int, secret: str = DATA_SECRET) -> str:
    """base64 → AES-256-ECB → 去 padding → utf-8。"""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    key = _md5(f"{ts}{secret}").encode("utf-8")
    decryptor = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    raw = decryptor.update(base64.b64decode(data)) + decryptor.finalize()
    if not raw:
        raise ValueError("空响应")
    pad = raw[-1]
    if pad < 1 or pad > 16:
        raise ValueError("padding 非法，可能是密钥或域名不对")
    return raw[:-pad].decode("utf-8")


def encrypt_payload(text: str, ts: int, secret: str = DATA_SECRET) -> str:
    """测试与自检用：把明文按同一套规则加密回 base64。"""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    key = _md5(f"{ts}{secret}").encode("utf-8")
    data = text.encode("utf-8")
    pad = 16 - len(data) % 16
    padded = data + bytes([pad]) * pad
    encryptor = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return base64.b64encode(encryptor.update(padded) + encryptor.finalize()).decode("ascii")


class JmComicAdapter:
    """禁漫 App API：搜索 + 详情。"""

    platform = "jmcomic"
    name = "禁漫天堂"
    nsfw = True

    def __init__(
        self,
        *,
        domains: tuple[str, ...] | None = None,
        client: httpx.AsyncClient | None = None,
        clock: Callable[[], int] = lambda: int(time.time()),
        rate_limit: float = 1.0,
        timeout: float = 20.0,
        use_setting: bool = True,
    ) -> None:
        env = os.environ.get(DOMAIN_ENV, "")
        listed = tuple(item.strip() for item in env.split(",") if item.strip())
        self.domains: list[str] = list(domains or listed or DEFAULT_DOMAINS)
        self._client = client
        self._clock = clock
        self._rate_limit = rate_limit
        self._timeout = timeout
        self._lock = asyncio.Lock()
        self._last_call = 0.0
        self._sleep = asyncio.sleep
        self._use_setting = use_setting
        self._setting: dict[str, str] = {}
        self._setting_at = 0.0
        self.setting_ttl = SETTING_TTL

    @property
    def base_urls(self) -> list[str]:
        return [f"https://{domain}" for domain in self.domains]

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = build_client(
                timeout=self._timeout,
                headers={"user-agent": ANDROID_UA, "accept": "application/json"},
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _throttle(self) -> None:
        if self._rate_limit <= 0:
            return
        loop = asyncio.get_running_loop()
        now = loop.time()
        wait = self._last_call + self._rate_limit - now
        if wait > 0:
            await self._sleep(wait)
        self._last_call = loop.time()

    def _headers(self) -> tuple[dict[str, str], int]:
        ts = int(self._clock())
        token, tokenparam = build_token(ts)
        return {"user-agent": ANDROID_UA, "token": token, "tokenparam": tokenparam}, ts

    async def _get(self, path: str, *, params: dict[str, Any] | None = None) -> Any:
        client = self._ensure_client()
        headers, ts = self._headers()
        last_error: Exception | None = None
        for domain in self.domains:
            await self._throttle()
            try:
                response = await client.get(
                    f"https://{domain}{path}", params=params, headers=headers
                )
            except httpx.HTTPError as exc:
                last_error = exc
                continue
            if response.status_code != 200:
                last_error = UpstreamError(f"{domain} HTTP {response.status_code}")
                continue
            try:
                payload = response.json()
            except ValueError as exc:
                last_error = ValueError(f"{domain} 返回的不是 JSON：{exc}")
                continue
            if payload.get("code") != 200:
                last_error = UpstreamError(
                    f"{domain} code={payload.get('code')} {payload.get('errorMsg', '')}".strip()
                )
                continue
            try:
                plain = decrypt_payload(payload["data"], ts)
            except Exception as exc:
                last_error = exc
                continue
            return json.loads(plain)
        raise UpstreamError(f"禁漫接口不可用：{last_error}")

    @property
    def img_host(self) -> str:
        return self._setting.get("img_host") or DEFAULT_IMG_HOST

    @property
    def web_base(self) -> str:
        """详情页用的站点域名，来自 /setting 的 main_web_host。"""
        host = self._setting.get("main_web_host")
        return f"https://{host}" if host else WEB_BASE

    async def _ensure_setting(self) -> None:
        """取 /setting 里的 CDN 与站点域名；失败就用内置常量，不影响主流程。"""
        if not self._use_setting:
            return
        loop = asyncio.get_running_loop()
        if self._setting and loop.time() - self._setting_at < self.setting_ttl:
            return
        try:
            data = await self._get("/setting")
        except UpstreamError:
            return
        picked = {
            key: str(data[key])
            for key in ("img_host", "main_web_host", "base_url", "cn_base_url")
            if data.get(key)
        }
        if picked:
            self._setting = picked
            self._setting_at = loop.time()

    def cover_url(self, comic_id: Any) -> str:
        return COVER_TEMPLATE.format(img_host=self.img_host, album_id=comic_id)

    async def fetch_cover(self, comic_id: Any) -> bytes:
        """取封面字节；调用方负责缓存落盘。"""
        client = self._ensure_client()
        url = self.cover_url(comic_id)
        response = await client.get(url, headers={"referer": f"{self.web_base}/"})
        if response.status_code != 200:
            raise UpstreamError(f"封面下载失败：HTTP {response.status_code}")
        return response.content

    async def search(self, keyword: str, page: int = 1) -> list[dict[str, Any]]:
        await self._ensure_setting()
        data = await self._get(
            "/search/photos", params={"search_query": keyword, "page": str(page)}
        )
        content = data.get("content") or []
        return [self._from_search(item) for item in content]

    async def detail(self, comic_id: str, **extra: Any) -> dict[str, Any]:
        await self._ensure_setting()
        data = await self._get("/album", params={"id": str(comic_id)})
        return self._from_album(data)

    def _from_search(self, item: dict[str, Any]) -> dict[str, Any]:
        album_id = str(item.get("id", ""))
        return {
            "id": album_id,
            "title": item.get("name", ""),
            "author": item.get("author", ""),
            "description": item.get("description", ""),
            "cover": item.get("image") or self.cover_url(album_id),
            "url": f"{self.web_base}/album/{album_id}/",
            "category": item.get("category", ""),
            "category_sub": item.get("category_sub", ""),
            "update_at": item.get("update_at", ""),
            "raw": item,
        }

    def _from_album(self, data: dict[str, Any]) -> dict[str, Any]:
        album_id = str(data.get("id", ""))
        images = data.get("images") or []
        chapters = [str(entry.get("id", "")) for entry in images if entry.get("id")]
        tags = [str(tag) for tag in (data.get("tags") or [])]
        raw = {
            "id": album_id,
            "title": data.get("name", ""),
            "author": "、".join(str(author) for author in (data.get("author") or [])),
            "description": data.get("description", ""),
            "cover": self.cover_url(album_id),
            "url": f"{self.web_base}/album/{album_id}/",
            "tags": tags,
            "pages": data.get("total_photos"),
            "chapters": chapters,
            "stats": {
                "views": data.get("total_views"),
                "likes": data.get("likes"),
                "comments": data.get("comment_total"),
                "updated_at": data.get("update_at"),
            },
            "raw": data,
        }
        return raw


__all__ = [
    "APP_VERSION",
    "DEFAULT_DOMAINS",
    "DEFAULT_IMG_HOST",
    "JmComicAdapter",
    "build_token",
    "decrypt_payload",
    "encrypt_payload",
]
