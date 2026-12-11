"""平台适配：各站点 API 封装与响应归一化。"""

from infra.platforms.normalize import (
    normalize_article,
    normalize_book,
    normalize_chapter,
    normalize_chapters,
    normalize_comic,
    normalize_item,
    normalize_product,
    normalize_video,
)

__all__ = [
    "normalize_article",
    "normalize_book",
    "normalize_chapter",
    "normalize_chapters",
    "normalize_comic",
    "normalize_item",
    "normalize_product",
    "normalize_video",
]
