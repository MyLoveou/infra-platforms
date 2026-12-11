"""平台响应归一化。

不同站点的字段命名差异很大。这里把书籍、视频、商品、文章收敛成一组
稳定字段，同时保留原始 `raw` 便于排查上游变化。

统一字段：
    platform / kind / id / title / creator / description / cover / url /
    tags / stats / extra / raw

各领域保留兼容字段（如书籍的 book_id / book_name），方便已有调用方平滑迁移。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

KIND_BOOK = "book"
KIND_VIDEO = "video"
KIND_PRODUCT = "product"
KIND_ARTICLE = "article"
KIND_COMIC = "comic"


def _first(raw: Mapping[str, Any], keys: Iterable[str], default: Any = None) -> Any:
    for key in keys:
        value = raw.get(key)
        if value is not None and value != "":
            return value
    return default


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _tags(value: Any) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    if isinstance(value, (list, tuple, set)):
        return [_text(item) for item in value if _text(item)]
    return [_text(value)]


def _compact(values: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in values.items()
        if value is not None and value != "" and value != [] and value != {}
    }


def normalize_item(
    platform: str,
    kind: str,
    raw: Mapping[str, Any],
    *,
    id_keys: Iterable[str] = ("id",),
    title_keys: Iterable[str] = ("title",),
    creator_keys: Iterable[str] = ("creator", "author"),
    description_keys: Iterable[str] = ("description", "abstract", "intro", "summary"),
    cover_keys: Iterable[str] = ("cover", "cover_url", "thumbnail", "pic"),
    url_keys: Iterable[str] = ("url", "web_url"),
    tags_keys: Iterable[str] = ("tags",),
    stats: Mapping[str, Any] | None = None,
    extra_keys: Iterable[str] = (),
    include_raw: bool = True,
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "platform": platform,
        "kind": kind,
        "id": _text(_first(raw, id_keys)),
        "title": _text(_first(raw, title_keys)),
        "creator": _text(_first(raw, creator_keys)),
        "description": _text(_first(raw, description_keys)),
        "cover": _text(_first(raw, cover_keys)),
        "url": _text(_first(raw, url_keys)),
        "tags": _tags(_first(raw, tags_keys)),
        "stats": _compact(stats or {}),
        "extra": _compact({key: raw.get(key) for key in extra_keys}),
    }
    if include_raw:
        item["raw"] = dict(raw)
    return item


def normalize_chapter(
    platform: str,
    raw: Mapping[str, Any],
    *,
    include_raw: bool = True,
) -> dict[str, Any]:
    chapter: dict[str, Any] = {
        "chapter_id": _text(_first(raw, ("chapter_id", "id"))),
        "title": _text(_first(raw, ("title", "chapter_title"))),
    }
    for key in ("index", "word_count", "is_paid", "division"):
        if raw.get(key) not in (None, ""):
            chapter[key] = raw[key]
    if raw.get("content") not in (None, ""):
        chapter["content"] = _text(raw["content"])
    if include_raw:
        chapter["raw"] = dict(raw)
    return chapter


def normalize_chapters(
    platform: str,
    chapters: Iterable[Mapping[str, Any]],
    *,
    include_raw: bool = True,
) -> list[dict[str, Any]]:
    return [normalize_chapter(platform, chapter, include_raw=include_raw) for chapter in chapters]


def normalize_book(
    platform: str,
    raw: Mapping[str, Any],
    *,
    detail: bool = False,
    include_raw: bool = True,
) -> dict[str, Any]:
    chapters = raw.get("chapters")
    stats = {
        "word_count": _first(raw, ("word_count", "text_count", "textCount")),
        "chapter_count": len(chapters) if isinstance(chapters, (list, tuple)) else None,
        "status": _first(raw, ("status",)),
        "category": _first(raw, ("category",)),
    }
    item = normalize_item(
        platform,
        KIND_BOOK,
        raw,
        id_keys=("book_id", "id"),
        title_keys=("book_name", "title"),
        creator_keys=("author", "userName"),
        description_keys=("abstract", "description", "intro"),
        cover_keys=("cover", "thumbnail", "coverUrl"),
        url_keys=("url", "book_url"),
        tags_keys=("tags",),
        stats=stats,
        extra_keys=("author_id", "bookmark_count", "is_paid", "division"),
        include_raw=include_raw,
    )
    item.update(
        {
            "book_id": item["id"],
            "book_name": item["title"],
            "author": item["creator"],
            "abstract": item["description"],
            "word_count": item["stats"].get("word_count"),
        }
    )
    for key in ("status", "category", "author_id", "bookmark_count"):
        if raw.get(key) not in (None, ""):
            item[key] = raw[key]
    for key in ("detail_available", "detail_source", "detail_error"):
        if key in raw:
            item[key] = raw[key]
    if detail:
        item["intro"] = _text(_first(raw, ("intro", "description", "abstract")))
    if isinstance(chapters, (list, tuple)) and chapters:
        item["chapters"] = normalize_chapters(platform, chapters, include_raw=include_raw)
    if raw.get("content") not in (None, ""):
        item["content"] = _text(raw.get("content"))
    return item


def normalize_video(
    platform: str,
    raw: Mapping[str, Any],
    *,
    include_raw: bool = True,
) -> dict[str, Any]:
    item = normalize_item(
        platform,
        KIND_VIDEO,
        raw,
        id_keys=("video_id", "id", "bvid", "aid"),
        title_keys=("title", "video_title"),
        creator_keys=("creator", "author", "uploader", "owner"),
        description_keys=("description", "desc", "summary"),
        cover_keys=("cover", "pic", "thumbnail"),
        url_keys=("url", "web_url"),
        tags_keys=("tags",),
        stats={
            "duration": _first(raw, ("duration", "length")),
            "view_count": _first(raw, ("view_count", "play", "views")),
            "like_count": _first(raw, ("like_count", "like")),
            "published_at": _first(raw, ("published_at", "pubdate", "created_at")),
        },
        extra_keys=("play_url", "owner_id", "category"),
        include_raw=include_raw,
    )
    if raw.get("play_url"):
        item["play_url"] = _text(raw["play_url"])
    if raw.get("subtitles"):
        item["subtitles"] = raw["subtitles"]
    return item


def normalize_product(
    platform: str,
    raw: Mapping[str, Any],
    *,
    include_raw: bool = True,
) -> dict[str, Any]:
    item = normalize_item(
        platform,
        KIND_PRODUCT,
        raw,
        id_keys=("product_id", "item_id", "id", "sku_id"),
        title_keys=("title", "name", "product_name"),
        creator_keys=("seller", "shop", "shop_name", "author"),
        description_keys=("description", "summary", "subtitle"),
        cover_keys=("cover", "image", "pic", "thumbnail"),
        url_keys=("url", "item_url"),
        tags_keys=("tags", "categories"),
        stats={
            "price": _first(raw, ("price", "sale_price")),
            "original_price": _first(raw, ("original_price", "list_price")),
            "currency": _first(raw, ("currency",)),
            "stock": _first(raw, ("stock", "quantity")),
            "sales": _first(raw, ("sales", "sold")),
            "rating": _first(raw, ("rating", "score")),
        },
        extra_keys=("seller_id", "shop_id", "sku_id", "sku", "category"),
        include_raw=include_raw,
    )
    return item


def normalize_comic(
    platform: str,
    raw: Mapping[str, Any],
    *,
    include_raw: bool = True,
) -> dict[str, Any]:
    """漫画元数据归一化。

    `tags` 保留上游原样（E-Hentai 的标签自带 `artist:`/`parody:` 这类前缀）；
    作者、作品、角色、系列这些分组字段放 `extra`，便于按维度检索。
    """
    item = normalize_item(
        platform,
        KIND_COMIC,
        raw,
        id_keys=("comic_id", "album_id", "gid", "id", "book_id"),
        title_keys=("title", "title_jpn", "name", "book_name"),
        creator_keys=("author", "creator", "uploader", "artist"),
        description_keys=("description", "intro", "abstract", "summary"),
        cover_keys=("cover", "thumb", "thumbnail", "pic", "image"),
        url_keys=("url", "web_url"),
        tags_keys=("tags",),
        stats={
            "pages": _first(raw, ("pages", "page_count", "pagesCount", "filecount", "total_photos")),
            "views": _first(raw, ("views", "view_count", "totalViews", "viewsCount", "total_views")),
            "likes": _first(raw, ("likes", "like_count", "totalLikes", "likesCount")),
            "rating": _first(raw, ("rating", "score")),
            "updated_at": _first(raw, ("updated_at", "update_date", "posted")),
            "status": _first(raw, ("status", "finished")),
        },
        extra_keys=("works", "actors", "series", "parody", "category", "language", "source_domain"),
        include_raw=include_raw,
    )
    if raw.get("nsfw") is not None:
        item["nsfw"] = bool(raw["nsfw"])
    authors = _first(raw, ("author", "creator", "uploader", "artist"))
    if isinstance(authors, (list, tuple)):
        item["creator"] = ", ".join(_text(author) for author in authors if _text(author))
    chapters = raw.get("chapters")
    if isinstance(chapters, (list, tuple)) and chapters:
        item["chapters"] = [
            normalize_chapter(
                platform,
                {**chapter, "chapter_id": chapter.get("chapter_id") or chapter.get("photo_id") or chapter.get("id")},
                include_raw=include_raw,
            )
            if isinstance(chapter, Mapping)
            else chapter
            for chapter in chapters
        ]
    return item


def normalize_article(
    platform: str,
    raw: Mapping[str, Any],
    *,
    include_raw: bool = True,
) -> dict[str, Any]:
    item = normalize_item(
        platform,
        KIND_ARTICLE,
        raw,
        id_keys=("article_id", "post_id", "id"),
        title_keys=("title",),
        creator_keys=("author", "creator", "userName"),
        description_keys=("summary", "abstract", "description"),
        cover_keys=("cover", "thumbnail", "image"),
        url_keys=("url", "web_url"),
        tags_keys=("tags",),
        stats={
            "published_at": _first(raw, ("published_at", "created_at", "date")),
            "word_count": _first(raw, ("word_count", "text_count", "textCount")),
            "view_count": _first(raw, ("view_count", "views", "read_count")),
        },
        extra_keys=("category", "source", "author_id"),
        include_raw=include_raw,
    )
    if raw.get("content") not in (None, ""):
        item["content"] = _text(raw.get("content"))
    if raw.get("summary") not in (None, ""):
        item["summary"] = _text(raw.get("summary"))
    return item
