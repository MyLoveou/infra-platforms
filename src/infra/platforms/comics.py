"""漫画站点统一入口。

每个源都是一份 JSON 规则（见 `rules/sources/`），这里只做分发、跨站聚合、
错误收集与字段归一化。
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from infra.core.errors import InvalidParamsError, UpstreamError
from infra.core.validation import require_text
from infra.platforms.jmcomic.api import JmComicAdapter
from infra.platforms.normalize import normalize_comic
from infra.platforms.rules.engine import RuleEngine, RuleEngineError
from infra.platforms.rules.model import ComicSource
from infra.platforms.rules.sources import SOURCE_NAMES, load_source

SCHEMA_VERSION = "1.0"
ACTIONS = ("search", "detail")


class Comics:
    """漫画元数据统一入口。规则源可替换，方便测试与自建源。"""

    def __init__(
        self,
        sources: dict[str, ComicSource] | None = None,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if sources is not None:
            self._sources: dict[str, ComicSource | JmComicAdapter] = dict(sources)
        else:
            self._sources = {name: load_source(name) for name in SOURCE_NAMES}
            self._sources["jmcomic"] = JmComicAdapter()
        self._client = client
        self._engines: dict[str, RuleEngine] = {}
        self._adapters: dict[str, JmComicAdapter] = {}

    def platforms(self) -> list[dict[str, Any]]:
        """返回已接入的源及其能力。"""
        rows = []
        for name, source in self._sources.items():
            if isinstance(source, JmComicAdapter):
                actions = dict.fromkeys(ACTIONS, True)
                domains = source.base_urls
            else:
                actions = {action: bool(getattr(source, action)) for action in ACTIONS}
                domains = list(source.base_urls)
            rows.append(
                {
                    "platform": name,
                    "name": source.name,
                    "actions": actions,
                    "nsfw": source.nsfw,
                    "domains": domains,
                }
            )
        return rows

    def _engine(self, platform: str) -> RuleEngine | JmComicAdapter:
        source = self._sources.get(platform)
        if source is None:
            raise InvalidParamsError(f"unknown comic platform: {platform}")
        if isinstance(source, JmComicAdapter):
            return source
        engine = self._engines.get(platform)
        if engine is None:
            engine = RuleEngine(source, self._client)
            self._engines[platform] = engine
        return engine

    async def aclose(self) -> None:
        for engine in self._engines.values():
            await engine.aclose()
        self._engines.clear()
        for source in self._sources.values():
            if isinstance(source, JmComicAdapter):
                await source.aclose()

    async def __aenter__(self) -> Comics:  # noqa: PYI034
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    def _targets(self, platforms: list[str] | None) -> list[str]:
        if platforms is None:
            return list(self._sources)
        if not platforms:
            raise InvalidParamsError("platform is empty")
        names = list(dict.fromkeys(platforms))
        for name in names:
            if name not in self._sources:
                raise InvalidParamsError(f"unknown comic platform: {name}")
        return names

    async def search(
        self,
        keyword: str,
        platforms: list[str] | None = None,
        page: int = 1,
        page_size: int = 10,
    ) -> dict[str, Any]:
        """跨站搜索；单站失败记入 errors，不影响其它源。"""
        keyword = require_text(keyword, "keyword", max_length=200)
        if page < 1:
            raise InvalidParamsError("page must be >= 1")
        if page_size < 1 or page_size > 50:
            raise InvalidParamsError("page_size must be between 1 and 50")
        names = self._targets(platforms)
        if len(names) > 10:
            raise InvalidParamsError("too many platforms (max 10)")

        async def one(name: str) -> list[dict[str, Any]]:
            raws = await self._engine(name).search(keyword, page=page)
            items = [normalize_comic(name, raw) for raw in raws[:page_size]]
            for item, raw in zip(items, raws, strict=False):
                if raw.get("chapters"):
                    item["chapters"] = [{"chapter_id": str(value), "title": ""} for value in raw["chapters"]]
            return items

        items: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        if len(names) == 1:
            try:
                items = await one(names[0])
            except (RuleEngineError, UpstreamError, httpx.HTTPError) as exc:
                errors.append({"platform": names[0], "message": str(exc)})
        else:
            results = await asyncio.gather(*(one(name) for name in names), return_exceptions=True)
            for name, result in zip(names, results, strict=True):
                if isinstance(result, Exception):
                    errors.append({"platform": name, "message": str(result)})
                    continue
                items.extend(result)
        return {
            "schema_version": SCHEMA_VERSION,
            "keyword": keyword,
            "page": page,
            "page_size": page_size,
            "kind": "comic",
            "items": items,
            "errors": errors,
        }

    async def cover(self, platform: str, comic_id: str) -> tuple[bytes, str]:
        """取封面字节与 MIME；禁漫走 App 的 CDN，规则源按详情里的封面地址下载。"""
        source = self._sources.get(platform)
        if source is None:
            raise InvalidParamsError(f"unknown comic platform: {platform}")
        if isinstance(source, JmComicAdapter):
            return await source.fetch_cover(comic_id), "image/jpeg"
        engine = self._engine(platform)
        try:
            raw = await engine.detail(comic_id)
            url = str(raw.get("cover") or "")
            if not url:
                raise RuleEngineError("详情里没有封面地址")
            return await engine.fetch_bytes(url)
        except RuleEngineError as exc:
            raise UpstreamError(f"{platform} 封面获取失败：{exc}") from exc

    async def detail(self, platform: str, comic_id: str, **extra: Any) -> dict[str, Any]:
        """取单条详情；`extra` 用于传规则需要的附加变量（如 eh 的 token）。"""
        comic_id = str(comic_id).strip()
        if not comic_id:
            raise InvalidParamsError("comic_id is empty")
        engine = self._engine(platform)
        try:
            raw = await engine.detail(comic_id, **extra)
        except RuleEngineError as exc:
            raise UpstreamError(f"{platform} 详情抓取失败：{exc}") from exc
        item = normalize_comic(platform, raw)
        if raw.get("chapters"):
            item["chapters"] = [{"chapter_id": str(value), "title": ""} for value in raw["chapters"]]
        return {
            "schema_version": SCHEMA_VERSION,
            "kind": "comic",
            "item": item,
        }
