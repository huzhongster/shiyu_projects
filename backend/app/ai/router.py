"""表级召回：把问题收敛到 3~6 张表，别把整张卡片塞给大模型。

不用向量库、不加分词依赖 —— 中文短问句里「关键词是否出现」已经足够。
三档权重：表名/别名 > 指标名 > 字段名，最后用描述里的 2 字片段做兜底加分。

召回失败（分数全为 0）时退回核心表 ``work_order`` + ``work_report`` —— 这两个
覆盖了绝大多数「产量多少」类问题，比让模型在 22 张表里瞎猜要好。
"""

from __future__ import annotations

from dataclasses import dataclass

from app.ai.schema_card import SchemaCard, TableCard

#: 分数为 0 时的兜底表
CORE_TABLES = ("work_order", "work_report")

#: 至少给几张表
MIN_TABLES = 3

#: 最多给几张表（再多提示词就超预算，且干扰模型判断）
MAX_TABLES = 6

#: 参与描述打分的片段长度（中文两字词最稳）
GRAM = 2

#: 描述兜底加分的上限
DESC_CAP = 6


@dataclass(frozen=True)
class RouteResult:
    tables: tuple[str, ...]
    scores: dict[str, int]
    reason: str = ""

    @property
    def top(self) -> str | None:
        return self.tables[0] if self.tables else None


def _grams(text: str) -> set[str]:
    body = "".join(ch for ch in text if ch.strip())
    if len(body) < GRAM:
        return set()
    return {body[i : i + GRAM] for i in range(len(body) - GRAM + 1)}


class SchemaRouter:
    """基于关键词命中的表路由器（纯函数，无 IO，好测）。"""

    def __init__(self, card: SchemaCard) -> None:
        self.card = card
        self._metric_index = self._build_metric_index(card)

    # ------------------------------------------------------------------ 打分
    @staticmethod
    def _build_metric_index(card: SchemaCard) -> dict[str, list[str]]:
        """``关键词 -> [表名]``，把指标别名也变成表的召回信号。"""
        index: dict[str, list[str]] = {}
        for metric in card.metrics.values():
            words = [metric.label, metric.key, *metric.aliases]
            for word in words:
                if word:
                    index.setdefault(word.lower(), []).append(metric.base)
        return index

    def _score(self, question: str, table: TableCard) -> int:
        q = question.lower()
        score = 0
        if table.label and table.label in question:
            score += 12
        for alias in table.aliases:
            if alias and alias in question:
                score += 8
                break
        # 字段中文名：命中就说明用户确实在问这张表的列
        hits = 0
        for field in table.fields:
            if field.is_custom or not field.label or field.label == field.name:
                continue
            if field.label in question:
                hits += 1
                if hits >= 3:
                    break
        score += hits * 3
        # 指标：问「良率」「工资」时把对应事实表拉进来
        for word, bases in self._metric_index.items():
            if table.name in bases and word and word in q:
                score += 6
                break
        # 描述兜底：分词太糙，只用来打破平手
        if table.desc:
            grams = _grams(question)
            overlap = sum(1 for gram in grams if gram in table.desc)
            score += min(DESC_CAP, overlap // 3)
        return score

    # ------------------------------------------------------------------ 选择
    def pick(self, question: str, *, min_tables: int = MIN_TABLES,
             max_tables: int = MAX_TABLES) -> RouteResult:
        text = (question or "").strip()
        candidates = [t for t in self.card.visible_tables()]
        scores = {t.name: self._score(text, t) for t in candidates}
        ranked = [t.name for t in candidates if scores[t.name] > 0]
        ranked.sort(key=lambda name: (-scores[name], candidates.index(self.card.table(name))))

        chosen = list(ranked[: max_tables])
        reason = "keyword"
        if len(chosen) < min_tables:
            for name in CORE_TABLES:
                if name in scores and name not in chosen:
                    chosen.append(name)
                    if len(chosen) >= min_tables:
                        break
            reason = "keyword+core" if ranked else "core"
        # 表不在白名单（功能被关掉）就跳过，别让调用方拿到无效名
        chosen = [name for name in chosen if name in self.card.tables]
        return RouteResult(tables=tuple(chosen), scores=scores, reason=reason)


def pick_tables(question: str, card: SchemaCard, **kwargs) -> RouteResult:
    return SchemaRouter(card).pick(question, **kwargs)


__all__ = [
    "CORE_TABLES",
    "MAX_TABLES",
    "MIN_TABLES",
    "RouteResult",
    "SchemaRouter",
    "pick_tables",
]
