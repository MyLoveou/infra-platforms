"""规则驱动的抓取引擎。

站点差异写在 JSON 规则里（请求模板 + 选择器 + 翻页），本包只负责取页、
解析、取字段，最后交给 `infra.platforms.normalize` 收敛成统一结构。
"""

from infra.platforms.rules.model import ComicSource, RequestSpec, SelectSpec
from infra.platforms.rules.selectors import evaluate, evaluate_one, unique

__all__ = [
    "ComicSource",
    "RequestSpec",
    "SelectSpec",
    "evaluate",
    "evaluate_one",
    "unique",
]
