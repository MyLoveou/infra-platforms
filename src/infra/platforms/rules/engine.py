"""规则引擎：取页 → 解析 → 取字段。

引擎本身不认识任何站点：域名族、请求模板、选择器、限速全在 `ComicSource`
里。加一个新源只需要加一份 JSON。
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx
from bs4 import BeautifulSoup
from bs4.element import Tag

from infra.platforms.http import build_client
from infra.platforms.rules.model import ComicSource, RequestSpec, SelectSpec
from infra.platforms.rules.selectors import doc_items, evaluate, json_items, unique

BASE64_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"""base64DecodeUtf8\(\s*['"]([A-Za-z0-9+/=]+)['"]"""),
    re.compile(r"""base64Decode\(\s*['"]([A-Za-z0-9+/=]+)['"]"""),
    re.compile(r"""atob\(\s*['"]([A-Za-z0-9+/=]+)['"]"""),
)

VARIABLE_PATTERN = re.compile(r"\{([a-z_][a-z0-9_]*)\}")


class RuleEngineError(RuntimeError):
    """请求失败或响应无法解析。"""


@dataclass
class Payload:
    """一次请求的解析结果：要么是 JSON，要么是 HTML 文档。"""

    kind: str
    data: Any = None
    doc: Tag | None = None
    text: str = ""

    @property
    def is_json(self) -> bool:
        return self.kind == "json"


def _render(value: Any, variables: Mapping[str, Any]) -> Any:
    """把模板里的 `{base}` / `{keyword}` / `{page}` / `{id}` 换成实际值。"""
    if isinstance(value, str):
        text = value.replace("{{", "{").replace("}}", "}")
        return VARIABLE_PATTERN.sub(lambda m: str(variables.get(m.group(1), m.group(0))), text)
    if isinstance(value, Mapping):
        return {key: _render(item, variables) for key, item in value.items()}
    if isinstance(value, list):
        return [_render(item, variables) for item in value]
    return value


def _unwrap_base64(html: str) -> str:
    """部分站点把正文包在 `base64DecodeUtf8("...")` 里，这里解一层。"""
    for pattern in BASE64_PATTERNS:
        match = pattern.search(html)
        if not match:
            continue
        try:
            decoded = base64.b64decode(match.group(1)).decode("utf-8", errors="replace")
        except ValueError:
            continue
        if "<" in decoded:
            return decoded
    return html


def _looks_like_json(text: str) -> bool:
    return text.lstrip().startswith(("{", "["))


class RuleEngine:
    """按规则抓取一个源。同一实例内共享限速与连接。"""

    def __init__(
        self,
        source: ComicSource,
        client: httpx.AsyncClient | None = None,
        *,
        timeout: float = 20.0,
        clock: Any = None,
        sleep: Any = None,
    ) -> None:
        self.source = source
        self._client = client
        self._owns_client = client is None
        self._timeout = timeout
        self._clock = clock or time.monotonic
        self._sleep = sleep or asyncio.sleep
        self._last_request_at = 0.0
        self._lock = asyncio.Lock()

    async def aclose(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    async def __aenter__(self) -> RuleEngine:  # noqa: PYI034
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = build_client(
                timeout=self._timeout,
                headers=self.source.headers_for(),
            )
        return self._client

    async def _throttle(self) -> None:
        interval = float(self.source.rate_limit or 0)
        if interval <= 0:
            return
        async with self._lock:
            elapsed = self._clock() - self._last_request_at
            if self._last_request_at and elapsed < interval:
                delay = self._sleep(interval - elapsed)
                if inspect.isawaitable(delay):
                    await delay
            self._last_request_at = self._clock()

    async def _request(self, spec: RequestSpec, variables: Mapping[str, Any]) -> Payload:
        client = self._ensure_client()
        last_error: Exception | None = None
        for base in self.source.base_urls:
            merged = dict(variables)
            merged.setdefault("base", base)
            url = str(_render(spec.url, merged))
            if not url.startswith("http"):
                url = base.rstrip("/") + "/" + url.lstrip("/")
            headers = self.source.headers_for({key: str(_render(value, merged)) for key, value in spec.headers.items()})
            body = _render(spec.body, merged)
            kwargs: dict[str, Any] = {"headers": headers}
            if body is not None and spec.method != "GET":
                if isinstance(body, str):
                    kwargs["content"] = body.encode("utf-8")
                else:
                    kwargs["json"] = body
            await self._throttle()
            try:
                response = await client.request(spec.method, url, **kwargs)
            except Exception as exc:  # 域名轮换：换下一个域再试
                last_error = exc
                continue
            if response.status_code >= 500:
                last_error = RuleEngineError(f"{url} 返回 {response.status_code}")
                continue
            if response.status_code >= 400:
                raise RuleEngineError(f"{url} 返回 {response.status_code}")
            return self._parse(response, base)
        raise RuleEngineError(f"{self.source.id} 所有域名都请求失败：{last_error}")

    async def fetch_bytes(self, url: str) -> tuple[bytes, str]:
        """取二进制资源（封面/插图），复用源的头与限速。"""
        if not url.startswith("http"):
            raise RuleEngineError(f"封面地址不是绝对地址：{url}")
        client = self._ensure_client()
        await self._throttle()
        try:
            response = await client.get(url, headers=self.source.headers_for())
        except Exception as exc:  # 网络失败统一抛引擎异常
            raise RuleEngineError(f"下载失败：{exc}") from exc
        if response.status_code != 200:
            raise RuleEngineError(f"{url} 返回 {response.status_code}")
        media_type = str(getattr(response, "headers", {}).get("content-type", "")).split(";")[0]
        return response.content, media_type or "application/octet-stream"

    def _parse(self, response: Any, base: str) -> Payload:
        content = getattr(response, "content", b"") or b""
        try:
            text = content.decode(self.source.charset) if content else getattr(response, "text", "")
        except (LookupError, UnicodeDecodeError):
            text = getattr(response, "text", "")
        content_type = str(getattr(response, "headers", {}).get("content-type", ""))
        if "json" in content_type or _looks_like_json(text):
            try:
                return Payload(kind="json", data=response.json(), text=text)
            except ValueError:
                pass
        html = _unwrap_base64(text)
        return Payload(kind="html", doc=BeautifulSoup(html, "html.parser"), text=html)

    async def _execute(self, spec: SelectSpec, variables: Mapping[str, Any]) -> Payload:
        payload = await self._request(spec.request, variables)
        if spec.base64_html and not payload.is_json:
            html = _unwrap_base64(payload.text)
            payload = Payload(kind="html", doc=BeautifulSoup(html, "html.parser"), text=html)
        return payload

    def _extract(self, spec: SelectSpec, item: Any, payload: Payload) -> dict[str, Any]:
        doc = item if not payload.is_json else None
        data = item if payload.is_json else None
        result: dict[str, Any] = {}
        for field_name, rule in spec.fields.items():
            values = evaluate(rule, doc=doc, data=data)
            result[field_name] = values[0] if values else ""
        for field_name, rule in spec.lists.items():
            result[field_name] = unique(evaluate(rule, doc=doc, data=data))
        for field_name, template in spec.derive.items():
            result[field_name] = VARIABLE_PATTERN.sub(
                lambda m: str(result.get(m.group(1), "")),
                template.replace("{{", "{").replace("}}", "}"),
            )
        return result

    def _members(self, spec: SelectSpec, payload: Payload) -> list[Any]:
        if payload.is_json:
            if not spec.list_rule:
                return [payload.data]
            return json_items(spec.list_rule, payload.data, flatten_single_list=True)
        return doc_items(spec.list_rule, payload.doc)

    async def _run(self, spec: SelectSpec, variables: Mapping[str, Any]) -> list[dict[str, Any]]:
        payload = await self._execute(spec, variables)
        items: list[dict[str, Any]] = []
        for member in self._members(spec, payload):
            if member is None:
                continue
            if not payload.is_json and not isinstance(member, Tag):
                continue
            record = self._extract(spec, member, payload)
            if any(str(value).strip() for value in record.values()):
                items.append(record)
        return items

    async def search(self, keyword: str, *, page: int = 1) -> list[dict[str, Any]]:
        """按关键词搜索，返回未归一化的条目。"""
        if self.source.search is None:
            raise RuleEngineError(f"{self.source.id} 没有 search 规则")
        variables = {"keyword": keyword, "key": keyword, "searchKey": keyword, "page": page, "searchPage": page, "id": keyword}
        return await self._run(self.source.search, variables)

    async def detail(self, comic_id: str, **extra: Any) -> dict[str, Any]:
        """取详情；规则需要额外变量（如 eh 的 token）时用 `extra` 传入。"""
        if self.source.detail is None:
            raise RuleEngineError(f"{self.source.id} 没有 detail 规则")
        variables = {"id": comic_id, "keyword": comic_id, **extra}
        items = await self._run(self.source.detail, variables)
        if not items:
            raise RuleEngineError(f"{self.source.id} 详情没有解析出字段：{comic_id}")
        return items[0]
