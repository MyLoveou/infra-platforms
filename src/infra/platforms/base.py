from __future__ import annotations

from abc import ABC, abstractmethod


class PlatformAdapter(ABC):
    """平台适配器基类。"""

    name: str

    @abstractmethod
    async def ping(self) -> bool:
        """探测上游可用性。"""
