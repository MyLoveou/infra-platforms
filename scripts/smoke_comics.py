"""漫画源冒烟脚本：对真实站点打一次请求，打印耗时与字段完整度。

不进 CI（会联网）。用法：

    python scripts/smoke_comics.py mangadex --keyword "girls band cry"
    python scripts/smoke_comics.py --all --keyword test --limit 2
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from typing import Any

from infra.platforms.comics import Comics
from infra.platforms.jmcomic.api import JmComicAdapter
from infra.platforms.rules.sources import SOURCE_NAMES, load_source

ALL_PLATFORMS: tuple[str, ...] = (*SOURCE_NAMES, "jmcomic")


def _build(platforms: list[str]) -> Comics:
    sources: dict[str, object] = {}
    for name in platforms:
        sources[name] = JmComicAdapter() if name == "jmcomic" else load_source(name)
    return Comics(sources)  # type: ignore[arg-type]


def _summary(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item.get("id"),
        "title": item.get("title"),
        "cover": (item.get("cover") or "")[:70],
        "url": item.get("url"),
        "tags": (item.get("tags") or [])[:3],
        "filled": {key: bool(value) for key, value in (item.get("raw") or {}).items()},
    }


async def run(platforms: list[str], keyword: str, limit: int) -> int:
    comics = _build(platforms)
    try:
        started = time.perf_counter()
        result = await comics.search(keyword, page_size=limit)
        elapsed = time.perf_counter() - started
        print(f"search {keyword!r} in {elapsed:.2f}s -> {len(result['items'])} items")
        for row in result["items"][:limit]:
            print(json.dumps(_summary(row), ensure_ascii=False, indent=2))
        for error in result["errors"]:
            print(f"ERROR {error['platform']}: {error['message']}")
        if not result["items"]:
            return 1
        first = result["items"][0]
        detail_started = time.perf_counter()
        try:
            detail = await comics.detail(first["platform"], first["id"])
        except Exception as exc:  # 冒烟脚本：把失败打出来即可
            print(f"DETAIL FAILED {first['platform']}: {exc}")
            return 1
        took = time.perf_counter() - detail_started
        print(f"detail {first['platform']}/{first['id']} in {took:.2f}s")
        print(json.dumps(_summary(detail["item"]), ensure_ascii=False, indent=2))
        return 0
    finally:
        await comics.aclose()


def main() -> int:
    parser = argparse.ArgumentParser(description="漫画源冒烟")
    parser.add_argument("platforms", nargs="*", help="源 id；留空配合 --all")
    parser.add_argument("--all", action="store_true", help="跑全部内置源")
    parser.add_argument("--keyword", default="test", help="搜索词")
    parser.add_argument("--limit", type=int, default=3, help="最多打印几条")
    args = parser.parse_args()
    platforms = list(ALL_PLATFORMS) if args.all else args.platforms
    if not platforms:
        parser.error("需要至少一个源，或使用 --all")
    return asyncio.run(run(platforms, args.keyword, args.limit))


if __name__ == "__main__":
    raise SystemExit(main())
