from __future__ import annotations

import json
import random
import re
import time
from pathlib import Path

import httpx

from infra.core.errors import UpstreamError
from infra.core.network import default_client
from infra.platforms.base import PlatformAdapter

_MS_TOKEN_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+-"
_rng = random.SystemRandom()
_CONFIG_PATH = Path(__file__).parent / "token_config.json"
_TIKTOK_DEVICE_RE = re.compile(
    r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__" type="application/json">\s*(.*?)\s*</script>',
    re.DOTALL,
)
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def _load_config() -> dict:
    return json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))


def _join_set_cookie(headers: httpx.Headers) -> str:
    cookies = headers.get_list("set-cookie")
    return "; ".join(c.split(";")[0] for c in cookies)


class DouyinAdapter(PlatformAdapter):
    """抖音 / TikTok token 生成适配（自包含，不依赖 f2）。

    虚假 msToken 为纯随机；ttwid / 真实 msToken / device_id 为 HTTP 调用，
    参数与接口沿用 f2（Apache-2.0，Johnserf-Seed/f2）的配置值。
    """

    name = "douyin"

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client or default_client(headers={"User-Agent": _USER_AGENT})

    async def ping(self) -> bool:
        return True

    @staticmethod
    def gen_false_ms_token() -> str:
        return "".join(_rng.choice(_MS_TOKEN_ALPHABET) for _ in range(182)) + "=="

    async def gen_ttwid(self) -> str:
        cfg = _load_config()
        try:
            resp = await self._client.post(
                cfg["ttwid_url"],
                content=cfg["ttwid_data"],
                headers={"Content-Type": "application/json; charset=utf-8"},
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise UpstreamError(f"ttwid request failed: {exc}") from exc
        ttwid = resp.cookies.get("ttwid")
        if ttwid is None:
            raise UpstreamError("ttwid not found in response")
        return ttwid

    async def gen_real_ms_token(self) -> str:
        cfg = _load_config()
        payload = json.dumps(
            {
                "magic": int(cfg["magic"]),
                "version": int(cfg["version"]),
                "dataType": int(cfg["dataType"]),
                "strData": cfg["strData"],
                "ulr": int(cfg["ulr"]),
                "tspFromClient": int(time.time() * 1000),
            }
        )
        try:
            resp = await self._client.post(
                cfg["mstoken_url"],
                content=payload,
                headers={"Content-Type": "application/json; charset=utf-8"},
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise UpstreamError(f"msToken request failed: {exc}") from exc
        ms_token = resp.cookies.get("msToken")
        if ms_token is None or len(ms_token) not in (164, 184):
            raise UpstreamError("msToken not found or invalid in response")
        return ms_token

    async def gen_device_id(self) -> dict:
        try:
            resp = await self._client.get("https://www.tiktok.com/", follow_redirects=True)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise UpstreamError(f"device id request failed: {exc}") from exc
        match = _TIKTOK_DEVICE_RE.search(resp.text)
        if match is None:
            raise UpstreamError("device id script not found")
        try:
            data = json.loads(match.group(1))
        except ValueError as exc:
            raise UpstreamError("device id response is not valid JSON") from exc
        wid = data.get("__DEFAULT_SCOPE__", {}).get("webapp.app-context", {}).get("wid")
        if wid is None:
            raise UpstreamError("device id (wid) not found")
        return {"deviceId": wid, "cookie": _join_set_cookie(resp.headers)}

    async def gen_tokens(self, kinds: list[str], count: int = 1) -> list[dict]:
        items: list[dict] = []
        for kind in kinds:
            for _ in range(count):
                try:
                    if kind == "msToken_false":
                        value = self.gen_false_ms_token()
                    elif kind == "ttwid":
                        value = await self.gen_ttwid()
                    elif kind == "msToken_real":
                        value = await self.gen_real_ms_token()
                    elif kind == "device_id":
                        value = (await self.gen_device_id())["deviceId"]
                    else:
                        raise UpstreamError(f"unsupported token kind: {kind}")
                except UpstreamError:
                    raise
                except Exception as exc:
                    raise UpstreamError(f"douyin token generation failed ({kind}): {exc}") from exc
                items.append({"kind": kind, "value": value})
        return items
