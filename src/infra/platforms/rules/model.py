"""规则模型。

一份源规则就是一段 JSON：请求模板 + 选择器 + 字段映射。这里只做反序列化与
基本校验，真正的取值逻辑在 `engine.py`，选择器语法在 `selectors.py`。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from infra.platforms.http import BROWSER_UA

DEFAULT_HEADERS: Mapping[str, str] = {
    "accept": "text/html,application/json;q=0.9,*/*;q=0.8",
    "accept-language": "zh-CN,zh;q=0.9,en;q=0.8",
    "user-agent": BROWSER_UA,
}

FIELD_ALIASES: Mapping[str, str] = {
    "id": "comic_id",
    "book_id": "comic_id",
    "album_id": "comic_id",
    "name": "title",
    "作者": "author",
    "封面": "cover",
    "简介": "description",
    "详情页": "url",
}


def _as_mapping(value: Any, *, what: str) -> Mapping[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise TypeError(f"{what} 必须是对象，收到 {type(value).__name__}")
    return value


def _as_str_map(value: Any, *, what: str) -> dict[str, str]:
    mapping = _as_mapping(value, what=what)
    return {str(key): str(item) for key, item in mapping.items()}


@dataclass(frozen=True)
class RequestSpec:
    """一次抓取的请求模板。`{base}` / `{keyword}` / `{page}` / `{id}` 由引擎填充。"""

    url: str
    method: str = "GET"
    body: Any = None
    headers: Mapping[str, str] = field(default_factory=dict)
    page_start: int = 1

    @classmethod
    def from_dict(cls, data: Any, *, what: str = "request") -> RequestSpec:
        mapping = _as_mapping(data, what=what)
        url = str(mapping.get("url") or "").strip()
        if not url:
            raise ValueError(f"{what}.url 不能为空")
        return cls(
            url=url,
            method=str(mapping.get("method") or "GET").upper(),
            body=mapping.get("body"),
            headers=_as_str_map(mapping.get("headers"), what=f"{what}.headers"),
            page_start=int(mapping.get("page_start") or 1),
        )


@dataclass(frozen=True)
class SelectSpec:
    """某个动作（搜索 / 详情）的取值规则。

    `list_rule` 为空表示整页就是一个对象（详情页常见）；有值时先按它取出
    一组节点或对象，再对每个成员套用 `fields`。
    """

    request: RequestSpec
    list_rule: str = ""
    fields: Mapping[str, str] = field(default_factory=dict)
    lists: Mapping[str, str] = field(default_factory=dict)
    derive: Mapping[str, str] = field(default_factory=dict)
    base64_html: bool = False

    @classmethod
    def from_dict(cls, data: Any, *, what: str = "select") -> SelectSpec:
        mapping = _as_mapping(data, what=what)
        request = RequestSpec.from_dict(mapping.get("request") or mapping, what=f"{what}.request")
        fields = {
            str(key): str(rule)
            for key, rule in _as_str_map(mapping.get("fields"), what=f"{what}.fields").items()
        }
        return cls(
            request=request,
            list_rule=str(mapping.get("list") or mapping.get("list_rule") or ""),
            fields=fields,
            lists=_as_str_map(mapping.get("lists"), what=f"{what}.lists"),
            derive=_as_str_map(mapping.get("derive"), what=f"{what}.derive"),
            base64_html=bool(mapping.get("base64_html")),
        )


@dataclass(frozen=True)
class ComicSource:
    """一个漫画源：域名族 + 两个动作 + 抓取策略。"""

    id: str
    name: str
    base_urls: tuple[str, ...]
    search: SelectSpec | None = None
    detail: SelectSpec | None = None
    charset: str = "utf-8"
    rate_limit: float = 1.0
    nsfw: bool = True
    headers: Mapping[str, str] = field(default_factory=dict)
    notes: str = ""

    @classmethod
    def from_dict(cls, data: Any) -> ComicSource:
        mapping = _as_mapping(data, what="source")
        source_id = str(mapping.get("id") or "").strip()
        if not source_id:
            raise ValueError("source.id 不能为空")
        name = str(mapping.get("name") or source_id).strip()
        raw_bases = mapping.get("base_urls") or ([mapping["base_url"]] if mapping.get("base_url") else [])
        if isinstance(raw_bases, str):
            raw_bases = [raw_bases]
        base_urls = tuple(str(item).rstrip("/") for item in raw_bases if str(item).strip())
        if not base_urls:
            raise ValueError(f"source[{source_id}].base_urls 不能为空")
        search = mapping.get("search")
        detail = mapping.get("detail")
        return cls(
            id=source_id,
            name=name,
            base_urls=base_urls,
            search=SelectSpec.from_dict(search, what=f"{source_id}.search") if search else None,
            detail=SelectSpec.from_dict(detail, what=f"{source_id}.detail") if detail else None,
            charset=str(mapping.get("charset") or "utf-8"),
            rate_limit=float(mapping.get("rate_limit") or 1.0),
            nsfw=bool(mapping.get("nsfw", True)),
            headers=_as_str_map(mapping.get("headers"), what=f"{source_id}.headers"),
            notes=str(mapping.get("notes") or ""),
        )

    def headers_for(self, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        """默认头 + 源头 + 动作头，后者覆盖前者。"""
        merged = dict(DEFAULT_HEADERS)
        merged.update(self.headers)
        if extra:
            merged.update(extra)
        return merged
