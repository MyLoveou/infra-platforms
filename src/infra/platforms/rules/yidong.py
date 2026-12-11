"""把「异次元」漫画源转换成本项目的规则模型。

异次元把每段规则摊平成 `ruleXxx` 字段（搜索/详情/目录/正文各一组），
选择器语法与 Legado 同源，但模板变量是单花括号的 JS 片段，例如
`https://api.test/view?id={$.id}`、`searchKey` / `searchPage`。

超过一半的源把 `ruleChapterList` / `ruleBookContent` 写成了 `:_H006_...`
这样的加密串，不先解密根本读不出来 —— 这类源直接判定为不可转换。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from infra.platforms.rules.legado import ConvertResult, convert

JS_VARIABLE = re.compile(r"\{\$\.([a-zA-Z_][\w.]*)\}")


class YidongError(ValueError):
    """源使用了加密规则或缺少必要字段。"""


def _looks_encrypted(value: str) -> bool:
    return bool(value) and value.strip().startswith(":_")


def _normalize_template(url: str) -> str:
    """`{$.id}` → `{id}`；`searchKey` / `searchPage` → `{keyword}` / `{page}`。"""
    text = JS_VARIABLE.sub(lambda match: "{" + match.group(1) + "}", url)
    text = text.replace("searchKey", "{keyword}").replace("searchPage", "{page}")
    return text


def _pick(payload: Mapping[str, Any], *names: str) -> str:
    for name in names:
        value = payload.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def convert_source(payload: Mapping[str, Any]) -> ConvertResult:
    """把一条异次元漫画源转成 Legado 结构再复用同一套翻译。"""
    for key in ("ruleChapterList", "ruleBookContent", "ruleSearchList", "ruleBookName"):
        if _looks_encrypted(str(payload.get(key) or "")):
            raise YidongError(f"{key} 是加密规则串，无法离线转换")
    url = _pick(payload, "bookSourceUrl", "bookSourceURL")
    if not url.startswith("http"):
        raise YidongError(f"bookSourceUrl 不是 URL：{url!r}")
    search_url = _normalize_template(_pick(payload, "ruleSearchUrl"))
    legado_like: dict[str, Any] = {
        "bookSourceUrl": url,
        "bookSourceName": _pick(payload, "bookSourceName") or url,
        "bookSourceComment": _pick(payload, "sourceRemark"),
        "searchUrl": search_url,
        "ruleSearch": {
            "bookList": _pick(payload, "ruleSearchList"),
            "name": _pick(payload, "ruleSearchName"),
            "author": _pick(payload, "ruleSearchAuthor"),
            "intro": _pick(payload, "ruleSearchIntro"),
            "coverUrl": _pick(payload, "ruleSearchCoverUrl"),
            "bookUrl": _pick(payload, "ruleSearchNoteUrl"),
        },
        "ruleBookInfo": {
            "name": _pick(payload, "ruleBookName"),
            "author": _pick(payload, "ruleBookAuthor"),
            "intro": _pick(payload, "ruleIntroduce"),
            "coverUrl": _pick(payload, "ruleCoverUrl"),
        },
    }
    result = convert(legado_like)
    result.warnings.insert(0, "由异次元源转换；目录/正文规则未转换（本阶段只做元数据）")
    return result
