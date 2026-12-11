"""把「阅读」(Legado) 书源 JSON 转成我们的规则模型。

Legado 的选择器是 jsoup 步进语法（`class.x.0@tag.a@href`），还允许 `@css:` /
`@json:` / `@XPath:` / `@js:` 前缀。这里只做保守翻译：

- `@css:` / `@json:` / `$.` 原样保留；
- 简单的步进链（`tag.a` / `class.item` / `id.main`，可带索引）翻成 CSS；
- `@XPath:`、`@js:`、`<js>`、`&&`、`||`、`%%` 一律跳过并记录原因，绝不猜。

翻译不了就明确告诉调用方，而不是产出一条看着像能用的错规则。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from infra.platforms.rules.model import ComicSource, RequestSpec, SelectSpec

STEP_TOKEN = re.compile(r"^(?P<kind>tag|class|id)\.(?P<name>[^.@\[\]]+)(?P<rest>.*)$")
INDEX_TOKEN = re.compile(r"^\.(?P<index>-?\d+)$")
ATTR_TAIL = re.compile(r"@(?P<attr>[A-Za-z_:][\w:-]*)\s*$")

UNSUPPORTED_PREFIXES = ("@XPath:", "//", "@js:", "<js>")


class ConvertResult:
    """转换结果：一个源 + 读不懂的字段清单。"""

    def __init__(self, source: ComicSource, warnings: list[str]) -> None:
        self.source = source
        self.warnings = warnings


def _split_rule(rule: str) -> tuple[str, str]:
    """把选择器与 `##正则##替换` 尾巴分开。"""
    index = rule.find("##")
    if index < 0:
        return rule.strip(), ""
    return rule[:index].strip(), rule[index:]


def _translate_step_chain(chain: str) -> tuple[str | None, list[str]]:
    """`class.item.0@tag.a@href` → `a`（取属性交给字段环节）。"""
    warnings: list[str] = []
    parts = [part for part in chain.split("@") if part]
    if not parts:
        return None, warnings
    if ATTR_TAIL.search(chain):
        parts = parts[:-1]
    selectors: list[str] = []
    for part in parts:
        token = part.strip()
        match = STEP_TOKEN.match(token)
        if not match:
            return None, warnings
        rest = match.group("rest")
        if rest and not INDEX_TOKEN.match(rest):
            return None, warnings
        if rest:
            warnings.append(f"索引 {rest} 已忽略（近似翻译）")
        kind = match.group("kind")
        name = match.group("name")
        selectors.append(f"#{name}" if kind == "id" else f".{name}" if kind == "class" else name)
    return (" > ".join(selectors) if selectors else None), warnings


def translate_rule(rule: str) -> tuple[str, list[str]]:
    """把一条 Legado 规则翻成我们的选择器；翻不了返回空串并说明原因。"""
    rule = (rule or "").strip()
    if not rule:
        return "", []
    for prefix in UNSUPPORTED_PREFIXES:
        if rule.startswith(prefix):
            return "", [f"不支持的选择器前缀 {prefix}：{rule}"]
    base, tail = _split_rule(rule)
    if any(marker in base for marker in ("&&", "||", "%%", "<js>")):
        return "", [f"不支持多规则连接符：{base}"]
    if base.startswith(("@css:", "@json:", "$")):
        return base + tail, []
    head = base
    attr = ""
    attr_match = ATTR_TAIL.search(head)
    if attr_match and not head.startswith(("@css:", "@json:")):
        attr = "@" + attr_match.group("attr")
        head = head[: attr_match.start()].rstrip("@")
    chain, warnings = _translate_step_chain(head)
    if chain is None:
        return "", [*warnings, f"无法翻译的步进语法：{rule}"]
    return f"@css:{chain}{attr}{tail}", warnings


def _convert_fields(rules: Mapping[str, Any], warnings: list[str]) -> dict[str, str]:
    fields: dict[str, str] = {}
    for name, rule in rules.items():
        if not isinstance(rule, str) or not rule.strip():
            continue
        translated, reasons = translate_rule(rule)
        warnings.extend(f"{name}: {reason}" for reason in reasons)
        if translated:
            fields[str(name)] = translated
    return fields


def _search_url(source: Mapping[str, Any]) -> RequestSpec | None:
    raw = str(source.get("searchUrl") or "")
    if not raw:
        return None
    url = raw
    if "," in raw:
        url, _, options = raw.partition(",")
        try:
            option = json.loads(options)
        except ValueError:
            option = {}
        return RequestSpec(
            url=url.strip(),
            method=str(option.get("method") or "GET").upper(),
            body=option.get("body"),
            headers={str(k): str(v) for k, v in (option.get("headers") or {}).items()},
        )
    return RequestSpec(url=url.strip())


def _slug(url: str) -> str:
    """用域名 + 路径片段拼一个稳定 id。"""
    body = re.sub(r"^https?://", "", url).rstrip("/")
    slug = re.sub(r"[^a-z0-9]+", "-", body.lower()).strip("-")
    return slug[:48] or "legado"


def convert(payload: Mapping[str, Any]) -> ConvertResult:
    """把一条 Legado 书源转成 `ComicSource`。"""
    warnings: list[str] = []
    base_url = str(payload.get("bookSourceUrl") or "").strip()
    name = str(payload.get("bookSourceName") or base_url or "legado").strip()
    if not base_url.startswith("http"):
        raise ValueError(f"bookSourceUrl 不是 URL：{base_url!r}")
    search_rule = payload.get("ruleSearch") or {}
    info_rule = payload.get("ruleBookInfo") or {}
    book_list = str(search_rule.get("bookList") or "")
    list_rule, reasons = translate_rule(book_list)
    warnings.extend(f"bookList: {reason}" for reason in reasons)
    search_spec: SelectSpec | None = None
    request = _search_url(payload)
    if request is not None:
        search_spec = SelectSpec(
            request=request,
            list_rule=list_rule,
            fields=_convert_fields(
                {
                    "title": search_rule.get("name"),
                    "author": search_rule.get("author"),
                    "description": search_rule.get("intro"),
                    "cover": search_rule.get("coverUrl"),
                    "url": search_rule.get("bookUrl"),
                },
                warnings,
            ),
        )
    detail_request = RequestSpec(url="{id}")
    detail_spec = SelectSpec(
        request=detail_request,
        fields=_convert_fields(
            {
                "title": info_rule.get("name"),
                "author": info_rule.get("author"),
                "description": info_rule.get("intro"),
                "cover": info_rule.get("coverUrl"),
            },
            warnings,
        ),
    )
    source = ComicSource(
        id=_slug(base_url),
        name=name,
        base_urls=(base_url.rstrip("/"),),
        search=search_spec,
        detail=detail_spec,
        nsfw=True,
        notes=f"由 Legado 书源转换：{payload.get('bookSourceComment') or ''}".strip(),
    )
    return ConvertResult(source=source, warnings=warnings)
