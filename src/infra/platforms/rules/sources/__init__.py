"""内置源规则加载。"""

from __future__ import annotations

import json
from functools import cache
from importlib.resources import files
from typing import Any

from infra.platforms.rules.model import ComicSource

SOURCE_NAMES: tuple[str, ...] = ("mangadex", "ehentai", "jmcomic", "nhentai")


def _read(name: str) -> dict[str, Any]:
    package = files(__package__ or "infra.platforms.rules.sources")
    raw = (package / f"{name}.json").read_text(encoding="utf-8")
    return json.loads(raw)


@cache
def load_source(name: str) -> ComicSource:
    """按名字加载内置源；未知名字抛 KeyError。"""
    if name not in SOURCE_NAMES:
        raise KeyError(f"未知的漫画源：{name}（可选：{', '.join(SOURCE_NAMES)}）")
    return ComicSource.from_dict(_read(name))


def load_all() -> dict[str, ComicSource]:
    """加载全部内置源。"""
    return {name: load_source(name) for name in SOURCE_NAMES}
