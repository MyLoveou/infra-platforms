"""HTTP 装配测试：代理探测与默认头。"""

from __future__ import annotations

import sys

import pytest

from infra.platforms import http as http_mod


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    http_mod.resolve_proxy.cache_clear()
    yield
    http_mod.resolve_proxy.cache_clear()


def test_proxy_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in http_mod.PROXY_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("INFRA_HTTP_PROXY", "127.0.0.1:7890")
    assert http_mod.resolve_proxy() == "http://127.0.0.1:7890"


def test_proxy_from_env_keeps_scheme(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in http_mod.PROXY_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HTTPS_PROXY", "socks5://127.0.0.1:1080")
    assert http_mod.resolve_proxy() == "socks5://127.0.0.1:1080"


def test_proxy_none_without_env_on_posix(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in http_mod.PROXY_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    assert http_mod.resolve_proxy() is None


def test_build_client_uses_browser_ua(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in http_mod.PROXY_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    client = http_mod.build_client(timeout=5.0, headers={"accept": "text/html"})
    assert client.headers["user-agent"] == http_mod.BROWSER_UA
    assert client.headers["accept"] == "text/html"
    assert client.timeout.connect == 5.0
