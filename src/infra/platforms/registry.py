from __future__ import annotations

from infra.platforms.base import PlatformAdapter
from infra.platforms.ciweimao.api import CiweimaoAdapter
from infra.platforms.douyin.tokens import DouyinAdapter
from infra.platforms.fanqie.api import FanqieAdapter
from infra.platforms.pixiv.api import PixivAdapter
from infra.platforms.qidian.api import QidianAdapter

_REGISTRY: dict[str, type[PlatformAdapter]] = {
    "fanqie": FanqieAdapter,
    "douyin": DouyinAdapter,
    "qidian": QidianAdapter,
    "ciweimao": CiweimaoAdapter,
    "pixiv": PixivAdapter,
}


def get(name: str) -> type[PlatformAdapter] | None:
    return _REGISTRY.get(name)


def names() -> list[str]:
    return list(_REGISTRY.keys())
