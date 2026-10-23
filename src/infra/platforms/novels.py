"""把番茄、起点、刺猬猫、Pixiv 小说收成同一组调用。"""

from __future__ import annotations

import asyncio
from typing import Any

from infra.core.errors import InfraError, InvalidParamsError
from infra.core.validation import require_identifier, require_text
from infra.platforms.normalize import normalize_book, normalize_chapter, normalize_chapters

SCHEMA_VERSION = "1.0"
ACTIONS = ("search", "book", "catalog", "chapter", "rank")

CAPABILITIES: dict[str, dict[str, bool]] = {
    "fanqie": {"search": True, "book": True, "catalog": True, "chapter": True, "rank": True},
    "qidian": {"search": True, "book": True, "catalog": True, "chapter": True, "rank": True},
    "ciweimao": {"search": True, "book": True, "catalog": True, "chapter": False, "rank": False},
    "pixiv": {"search": True, "book": True, "catalog": False, "chapter": False, "rank": False},
}


class Novels:
    """小说站点统一入口。各站原有适配器方法保持不变，这里只做分发和字段对齐。"""

    def __init__(self, adapters: dict[str, Any]) -> None:
        unknown = set(adapters) - set(CAPABILITIES)
        if unknown:
            raise InvalidParamsError(f"unknown novel platform: {', '.join(sorted(unknown))}")
        self._adapters = adapters

    def platforms(self) -> list[dict[str, Any]]:
        """返回已接入站点及其支持的动作。"""
        return [{"platform": name, **CAPABILITIES[name]} for name in CAPABILITIES if name in self._adapters]

    def _adapter(self, platform: str, action: str) -> Any:
        if platform not in CAPABILITIES or platform not in self._adapters:
            raise InvalidParamsError(f"unknown novel platform: {platform}")
        if not CAPABILITIES[platform][action]:
            raise InvalidParamsError(f"{platform} does not support {action}")
        return self._adapters[platform]

    def _targets(self, platforms: list[str] | None, action: str) -> list[str]:
        if platforms is not None:
            if not platforms:
                raise InvalidParamsError("platform is empty")
            if len(platforms) > 10:
                raise InvalidParamsError("too many platforms (max 10)")
            names = list(dict.fromkeys(platforms))
            for name in names:
                self._adapter(name, action)
            return names
        return [name for name, caps in CAPABILITIES.items() if name in self._adapters and caps[action]]

    async def search(
        self,
        keyword: str,
        platforms: list[str] | None = None,
        page: int = 1,
        page_size: int = 10,
    ) -> dict[str, Any]:
        """搜索。不传 `platforms` 时查询全部支持搜索的站点；多站时单站失败记入 errors。"""
        keyword = require_text(keyword, "keyword", max_length=200)
        names = self._targets(platforms, "search")
        if page < 1:
            raise InvalidParamsError("page must be >= 1")
        if page_size < 1 or page_size > 50:
            raise InvalidParamsError("page_size must be between 1 and 50")

        async def one(name: str) -> list[dict[str, Any]]:
            return [normalize_book(name, item) for item in await self._search_raw(name, keyword, page, page_size)]

        if len(names) == 1:
            items = await one(names[0])
            errors: list[dict[str, str]] = []
        else:
            results = await asyncio.gather(*(one(name) for name in names), return_exceptions=True)
            items = []
            errors = []
            for name, result in zip(names, results, strict=True):
                if isinstance(result, Exception):
                    message = result.message if isinstance(result, InfraError) else str(result)
                    errors.append({"platform": name, "message": message})
                    continue
                items.extend(result)
        return {
            "schema_version": SCHEMA_VERSION,
            "items": items,
            "page": page,
            "page_size": page_size,
            "errors": errors,
        }

    async def _search_raw(self, platform: str, keyword: str, page: int, page_size: int) -> list[dict[str, Any]]:
        adapter = self._adapter(platform, "search")
        if platform == "fanqie":
            return (await adapter.search(keyword, page - 1, page_size))[:page_size]
        if platform == "qidian":
            if page != 1:
                raise InvalidParamsError("qidian search only supports page=1")
            return await adapter.search(keyword, 0, page_size)
        if platform == "ciweimao":
            return await adapter.search(keyword, page)
        return await adapter.search_novels(keyword, page)

    async def book(self, platform: str, book_id: str) -> dict[str, Any]:
        """获取书籍详情；Pixiv 额外返回 `content` 正文。"""
        book_id = require_identifier(book_id, "book_id")
        adapter = self._adapter(platform, "book")
        if platform == "pixiv":
            raw = await adapter.novel(book_id)
            source = {
                "book_id": book_id,
                "book_name": raw.get("title"),
                "author": raw.get("userName"),
                "intro": raw.get("description"),
                "cover": raw.get("coverUrl"),
                "word_count": raw.get("textCount"),
                "content": raw.get("content"),
                "tags": raw.get("tags"),
            }
        else:
            source = await adapter.book(book_id)
        source = {**source, "book_id": source.get("book_id") or book_id}
        item = normalize_book(platform, source, detail=True)
        item["schema_version"] = SCHEMA_VERSION
        return item

    async def catalog(self, platform: str, book_id: str) -> dict[str, Any]:
        """章节目录。番茄目录来自书籍页，起点和刺猬猫走各自目录接口。"""
        book_id = require_identifier(book_id, "book_id")
        adapter = self._adapter(platform, "catalog")
        if platform == "fanqie":
            raw = (await adapter.book(book_id)).get("chapters") or []
        else:
            raw = await adapter.catalog(book_id)
        return {
            "schema_version": SCHEMA_VERSION,
            "platform": platform,
            "book_id": book_id,
            "chapters": normalize_chapters(platform, raw),
        }

    async def chapter(self, platform: str, chapter_id: str, book_id: str = "") -> dict[str, Any]:
        """章节正文。起点必须同时提供 book_id。"""
        chapter_id = require_identifier(chapter_id, "chapter_id")
        adapter = self._adapter(platform, "chapter")
        if platform == "qidian":
            if not book_id:
                raise InvalidParamsError("qidian chapter requires book_id")
            book_id = require_identifier(book_id, "book_id")
            raw = await adapter.chapter(book_id, chapter_id)
        else:
            raw = await adapter.chapter(chapter_id)
        chapter = normalize_chapter(
            platform,
            {
                **raw,
                "chapter_id": raw.get("chapter_id") or chapter_id,
            },
        )
        return {
            "schema_version": SCHEMA_VERSION,
            "platform": platform,
            "book_id": book_id or str(raw.get("book_id") or ""),
            **chapter,
        }

    async def rank(self, platform: str, rank_type: str = "", page: int = 1) -> dict[str, Any]:
        """榜单。起点可传 rank_type 与 page，番茄忽略这两个参数。"""
        adapter = self._adapter(platform, "rank")
        if page < 1:
            raise InvalidParamsError("page must be >= 1")
        if rank_type:
            rank_type = require_identifier(rank_type, "rank_type")
        if platform == "qidian":
            raw = await adapter.rank(rank_type, page)
        else:
            raw = await adapter.rank()
        return {
            "schema_version": SCHEMA_VERSION,
            "platform": platform,
            "items": [normalize_book(platform, item) for item in raw],
            "page": page,
        }
