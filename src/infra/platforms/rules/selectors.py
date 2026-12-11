"""规则选择器求值。

语法子集（与「阅读」书源、异次元漫画源的常见写法兼容）：

    @css:<selector>            取节点文本（去掉首尾空白）
    @css:<selector>@href       取属性（@src / @data-original / @html 同理）
    @json:<path>               点路径取值，支持 [i] 与 [*]
    ##<regex>##<replacement>   对取值结果做正则替换，可连续出现多组

不带前缀时按 CSS 处理（阅读书源的默认行为）。求值结果统一是 `list[str]`，
需要单值时由调用方取第一个。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from bs4 import BeautifulSoup
from bs4.element import Tag

JSON_PREFIX = "@json:"
CSS_PREFIX = "@css:"
REGEX_MARKER = "##"

_ATTR_ALIASES = {
    "@text": "__text__",
    "@html": "__html__",
}


def _to_python_replacement(replacement: str) -> str:
    """书源用 `$1` 引用分组，Python 用 `\\1`，这里做一次转换。"""
    return re.sub(r"\$(\d+)", r"\\\1", replacement)


def _split_regex(rule: str) -> tuple[str, list[tuple[re.Pattern[str], str]]]:
    """把 `@css:x@text##a##b##c##d` 拆成基础选择器与正则替换链。"""
    parts = rule.split(REGEX_MARKER)
    base = parts[0].strip()
    subs: list[tuple[re.Pattern[str], str]] = []
    rest = parts[1:]
    for index in range(0, len(rest) - 1, 2):
        pattern = rest[index]
        replacement = _to_python_replacement(rest[index + 1])
        if not pattern:
            continue
        subs.append((re.compile(pattern), replacement))
    return base, subs


def _apply_regex(values: list[str], subs: list[tuple[re.Pattern[str], str]]) -> list[str]:
    for pattern, replacement in subs:
        values = [pattern.sub(replacement, value) for value in values]
    return values


def _clean(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())


def _css_target(base: str) -> tuple[str, str]:
    """拆出 `选择器` 与 `取哪个字段`（text / html / 属性名）。"""
    selector = base
    field = "__text__"
    body = base.removeprefix(CSS_PREFIX)
    if "@" in body:
        head, _, tail = body.rpartition("@")
        if head and tail and " " not in tail and "[" not in tail:
            selector = head
            field = _ATTR_ALIASES.get("@" + tail, tail)
        else:
            selector = body
    else:
        selector = body
    return selector.strip(), field


def _select_css(base: str, doc: BeautifulSoup | Tag | None) -> list[str]:
    if doc is None:
        return []
    selector, field = _css_target(base)
    if not selector:
        return []
    try:
        nodes = doc.select(selector)
    except Exception:  # 选择器语法错误一律视为没命中，由上游判定字段缺失
        return []
    values: list[str] = []
    for node in nodes:
        if field == "__text__":
            values.append(_clean(node.get_text()))
        elif field == "__html__":
            values.append(str(node))
        else:
            values.append(_clean(node.get(field)))
    return values


def _parse_json_path(path: str) -> list[str]:
    body = path.removeprefix(JSON_PREFIX)
    body = body.strip()
    body = body.removeprefix("$")
    body = body.lstrip(".")
    segments: list[str] = []
    for chunk in body.split("."):
        chunk = chunk.strip()
        if chunk:
            segments.append(chunk)
    return segments


def json_items(path: str, data: Any, *, flatten_single_list: bool = False) -> list[Any]:
    """按 JSON 路径取出原始对象（不转字符串）。

    `flatten_single_list=True` 时，若结果恰好是一个数组（`$.data` 这种写法），
    就把数组元素当作成员返回，供引擎逐项取字段。
    """
    segments = _parse_json_path(path)
    current: list[Any] = [data]
    for segment in segments:
        key = segment
        indexes: list[int | str] = []
        while key.endswith("]"):
            open_index = key.rfind("[")
            if open_index < 0:
                break
            inner = key[open_index + 1 : -1].strip()
            indexes.insert(0, "*" if inner == "*" else int(inner) if inner.lstrip("-").isdigit() else inner)
            key = key[:open_index]
        next_values: list[Any] = []
        for value in current:
            base_value = value
            if key:
                if isinstance(base_value, Mapping):
                    base_value = base_value.get(key)
                else:
                    continue
            if not indexes:
                next_values.append(base_value)
                continue
            candidates = base_value if isinstance(base_value, list) else [base_value]
            for index in indexes:
                if index == "*":
                    next_values.extend(candidates)
                elif isinstance(index, int) and -len(candidates) <= index < len(candidates):
                    next_values.append(candidates[index])
        current = next_values
    if flatten_single_list and len(current) == 1 and isinstance(current[0], list):
        return list(current[0])
    return current


def _flatten_values(value: Any) -> list[str]:
    """把取到的对象摊平成字符串列表：字典取各值，列表取各元素。"""
    if isinstance(value, Mapping):
        return [item for item in value.values() for item in _flatten_values(item)]
    if isinstance(value, list | tuple):
        return [item for entry in value for item in _flatten_values(entry)]
    cleaned = _clean(value)
    return [cleaned] if cleaned else []


def _select_json(base: str, data: Any) -> list[str]:
    return [text for value in json_items(base, data) for text in _flatten_values(value)]


def doc_items(list_rule: str, doc: BeautifulSoup | Tag | None) -> list[Tag]:
    """按 CSS 规则取出节点列表；规则为空时把整篇文档当作唯一成员。"""
    if doc is None:
        return []
    if not list_rule:
        return [doc] if isinstance(doc, Tag) else []
    base, _subs = _split_regex(list_rule.strip())
    selector, _field = _css_target(base)
    if not selector:
        return []
    try:
        return list(doc.select(selector))
    except Exception:  # 选择器语法错误视为没命中
        return []



def evaluate(
    rule: str,
    *,
    doc: BeautifulSoup | Tag | None = None,
    data: Any = None,
    text: str = "",
) -> list[str]:
    """按规则取值，返回字符串列表；规则为空或无法识别时返回空列表。"""
    if not rule or not rule.strip():
        return []
    base, subs = _split_regex(rule.strip())
    if not base:
        base = "__root__"
    if base == "__root__":
        values = [text] if text else []
    elif base.startswith(JSON_PREFIX) or (data is not None and base.startswith("$")):
        values = _select_json(base, data)
    else:
        values = _select_css(base, doc)
    values = [value for value in _apply_regex(values, subs) if value != ""]
    return values


def evaluate_one(rule: str, **kwargs: Any) -> str:
    """取第一个值；没命中返回空串。"""
    values = evaluate(rule, **kwargs)
    return values[0] if values else ""


def join_values(values: Iterable[str]) -> str:
    """把多个值合成一个字段（去重保序）。"""
    seen: dict[str, None] = {}
    for value in values:
        if value:
            seen.setdefault(value, None)
    return ", ".join(seen)


def unique(values: Iterable[str]) -> list[str]:
    """去重保序，丢弃空值。"""
    seen: dict[str, None] = {}
    for value in values:
        if value:
            seen.setdefault(value, None)
    return list(seen)
