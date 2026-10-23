from __future__ import annotations

from abc import ABC, abstractmethod


class PlatformAdapter(ABC):
    """平台适配器基类。"""

    name: str

    @abstractmethod
    async def ping(self) -> bool:
        """探测上游可用性。"""

    async def aclose(self) -> None:
        """关闭适配器持有的 HTTP 客户端。"""
        client = getattr(self, "_client", None)
        if client is not None:
            await client.aclose()
