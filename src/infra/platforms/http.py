"""HTTP 客户端装配：统一 UA、超时与系统代理。

漫画站大多在墙外，直连会拿到被污染的 DNS 结果。这里按顺序找代理：
环境变量 → Windows 系统代理；找不到就直连，由调用方决定是否降级。
"""

from __future__ import annotations

import os
import sys
from functools import lru_cache

import httpx

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)
PROXY_ENV_KEYS = ("INFRA_HTTP_PROXY", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy")


@lru_cache(maxsize=1)
def resolve_proxy() -> str | None:
    """返回 `http://host:port`；没有可用代理时返回 None。"""
    for key in PROXY_ENV_KEYS:
        value = os.environ.get(key, "").strip()
        if value:
            return value if "://" in value else f"http://{value}"
    if sys.platform != "win32":
        return None
    try:
        import winreg
    except ImportError:  # pragma: no cover - 非 Windows
        return None
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        ) as key:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
    except OSError:
        return None
    if not enabled or not server:
        return None
    if "=" in server:
        for part in server.split(";"):
            name, _, address = part.partition("=")
            if name.strip().lower() in {"http", "https"} and address:
                return address if "://" in address else f"http://{address}"
        return None
    return server if "://" in server else f"http://{server}"


def build_client(
    *,
    timeout: float = 20.0,
    headers: dict[str, str] | None = None,
    proxy: str | None = None,
) -> httpx.AsyncClient:
    """装配一个带 UA、超时与代理的 AsyncClient。"""
    merged = {"user-agent": BROWSER_UA}
    merged.update(headers or {})
    resolved = proxy if proxy is not None else resolve_proxy()
    return httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=True,
        headers=merged,
        proxy=resolved,
    )
