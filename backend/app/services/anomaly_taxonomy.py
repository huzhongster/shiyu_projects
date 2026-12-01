"""异常分类体系：5M1E 维度 + 与安灯 ``type`` 的双向映射。

为什么要有这一层
----------------
安灯原有 ``type`` 是**处置口径**（缺料 / 设备故障 / 质量异常 / 图纸 / 工艺 / 其他），
它决定了谁来接单；而车间口语描述的是**原因归属**（人机料法测环）。

两者不是一一映射（"操作工不会做" 与 "环境太暗" 在安灯里都只能落到 "其他"），
所以这里**不修改** ``andon_call.type``，而是新增 ``category_5m1e`` 维度：

* 5M1E 用于**统计分析**（哪一类原因最常发生）与**责任人匹配**；
* ``type`` 仍由 5M1E 反查得出，保证安灯看板/SLA/升级逻辑完全不变。
"""

from __future__ import annotations

import re
from typing import Iterable

#: 5M1E 六大类
CATEGORY_5M1E = {
    "MAN": "人",
    "MACHINE": "机",
    "MATERIAL": "料",
    "METHOD": "法",
    "MEASUREMENT": "测",
    "ENVIRONMENT": "环",
}

#: 5M1E → 安灯 ``type``（图纸问题单列，见 ``classify()`` 的 ``DRAWING`` 判定）
TO_CALL_TYPE = {
    "MAN": "OTHER",
    "MACHINE": "EQUIPMENT",
    "MATERIAL": "MATERIAL",
    "METHOD": "PROCESS",
    "MEASUREMENT": "QUALITY",
    "ENVIRONMENT": "OTHER",
}

#: 安灯 ``type`` → 5M1E（用于历史数据补全与统计对齐）
FROM_CALL_TYPE = {
    "EQUIPMENT": "MACHINE",
    "MATERIAL": "MATERIAL",
    "QUALITY": "MEASUREMENT",
    "PROCESS": "METHOD",
    "DRAWING": "METHOD",
    "OTHER": "MAN",
}

#: 安灯 type 的中文名（与 ``andon_service.CALL_TYPES`` 保持一致，此处避免循环引用）
CALL_TYPE_LABELS = {
    "MATERIAL": "缺料",
    "EQUIPMENT": "设备故障",
    "QUALITY": "质量异常",
    "DRAWING": "图纸问题",
    "PROCESS": "工艺异常",
    "OTHER": "其他",
}

#: 口语关键词 → 5M1E。**顺序即优先级**：靠前的类先命中就先赢，
#: 因为「设备漏油导致缺料」这种复合描述，主因是设备。
CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "MACHINE": (
        "设备", "机器", "机床", "异响", "报警", "停机", "停了", "卡料", "卡住",
        "漏油", "漏气", "跳闸", "断刀", "崩刀", "主轴", "电机", "气缸", "油压",
        "精度", "抖动", "过热", "不转", "坏了", "故障", "维修",
    ),
    "MATERIAL": (
        "缺料", "没料", "断料", "来料", "物料", "原材料", "混料", "料错", "批次错",
        "料不够", "不良料", "毛坯", "材质", "规格不对", "供应商",
    ),
    "METHOD": (
        "工艺", "图纸", "参数", "程序", "版本", "作业指导", "sop", "SOP", "工装",
        "夹具", "模具", "刀补", "程序错", "照着做", "流程", "标准不对", "装配顺序",
    ),
    "MEASUREMENT": (
        "尺寸", "公差", "超差", "量具", "检具", "卡尺", "千分尺", "三坐标",
        "测不准", "检验", "测量", "读数", "仪器", "校准", "偏大", "偏小",
    ),
    "MAN": (
        "不会", "不懂", "漏做", "做错", "人不够", "新手", "没培训", "操作失误",
        "忘了", "装反", "疏忽", "人手", "顶岗", "旷工",
    ),
    "ENVIRONMENT": (
        "温度", "湿度", "照明", "太暗", "粉尘", "5S", "场地", "漏水", "地面积水",
        "噪音", "电压", "气压不稳", "空调", "环境", "空间不够", "闷热",
    ),
}

#: 图纸问题优先于「法」——图纸错了要工程改图，处置人完全不同
DRAWING_WORDS = ("图纸", "工程图", "cad", "CAD", "图号", "版本对不上", "图纸错")

#: 停线/大面积影响的信号词（决定 ``is_line_stop`` 与等级）
#: 车间口语里「停机 / 停台」等同于该机台停摆，也要算停线信号——
#: 少了它们，工人喊「已经停机等维修」反而被判成不影响生产。
LINE_STOP_WORDS = (
    "停线", "全线停", "整条线", "整个车间", "全部停", "不能生产", "没法生产",
    "无法生产", "停产", "开不了机", "停机", "停台",
)

#: 严重度信号词 → L1/L2/L3
LEVEL_WORDS = {
    "L3": ("全厂", "客户", "停线", "停产", "批量", "整批", "全部报废", "重大"),
    "L2": ("整个班组", "一批", "多个", "反复", "连续", "影响交期", "两天"),
}

#: 中文类别名（前端直接展示）
CATEGORY_LABELS = {key: f"{value}" for key, value in CATEGORY_5M1E.items()}

#: 5M1E → 建议默认处置角色（责任人匹配失败时的兜底）
DEFAULT_ROLE = {
    "MAN": "R2",
    "MACHINE": "R2",
    "MATERIAL": "R4",
    "METHOD": "R2",
    "MEASUREMENT": "R5",
    "ENVIRONMENT": "R2",
}


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def hit_keywords(text: str, category: str) -> list[str]:
    """返回该类别在文本中命中的关键词（去重保序）。"""
    body = normalize(text)
    out: list[str] = []
    for word in CATEGORY_KEYWORDS.get(category, ()):
        if word in body and word not in out:
            out.append(word)
    return out


def score(text: str) -> dict[str, int]:
    """各 5M1E 维度的关键词命中数。"""
    body = normalize(text)
    return {key: sum(1 for word in words if word in body)
            for key, words in CATEGORY_KEYWORDS.items()}


def classify(text: str, *, default: str = "MACHINE") -> tuple[str, list[str]]:
    """规则分类：返回 ``(5M1E, 命中关键词)``。

    打分规则是「命中数最多者胜」，平票时按 ``CATEGORY_KEYWORDS`` 的书写顺序
    （即 ``MACHINE → MATERIAL → METHOD → MEASUREMENT → MAN → ENVIRONMENT``），
    因为现场描述里设备/来料问题最常被提到，误判代价也最小。
    """
    scores = score(text)
    best = max(scores.values()) if scores else 0
    if best <= 0:
        return default, []
    for key in CATEGORY_KEYWORDS:
        if scores.get(key, 0) == best:
            return key, hit_keywords(text, key)
    return default, []


def is_drawing(text: str) -> bool:
    body = normalize(text)
    return any(word in body for word in DRAWING_WORDS)


def call_type_of(category5m1e: str, text: str = "") -> str:
    """5M1E → 安灯 ``type``（图纸问题单独判定）。"""
    key = str(category5m1e or "").upper()
    if key == "METHOD" and is_drawing(text):
        return "DRAWING"
    return TO_CALL_TYPE.get(key, "OTHER")


def category_of_call_type(call_type: str) -> str:
    return FROM_CALL_TYPE.get(str(call_type or "").upper(), "MAN")


def is_line_stop(text: str) -> bool:
    body = normalize(text)
    return any(word in body for word in LINE_STOP_WORDS)


def level_of(text: str, *, default: str = "L1") -> str:
    """从描述里推断等级（L3 > L2 > 默认 L1）。"""
    body = normalize(text)
    for level in ("L3", "L2"):
        if any(word in body for word in LEVEL_WORDS.get(level, ())):
            return level
    return default


def keywords_of(text: str) -> list[str]:
    """抽取全部命中的关键词（跨类别去重保序），落库到 ``symptom_keywords``。"""
    body = normalize(text)
    out: list[str] = []
    for words in CATEGORY_KEYWORDS.values():
        for word in words:
            if word in body and word not in out:
                out.append(word)
    for word in LINE_STOP_WORDS + DRAWING_WORDS:
        if word in body and word not in out:
            out.append(word)
    return out


def title_of(text: str, category5m1e: str, *, limit: int = 40) -> str:
    """生成安灯标题：「机 · 主轴异响」这类短标题，便于看板一眼看懂。"""
    body = normalize(text)
    label = CATEGORY_5M1E.get(str(category5m1e or "").upper(), "异常")
    hits = hit_keywords(body, str(category5m1e or "").upper())
    core = "、".join(hits[:2]) if hits else (body[:limit] or "现场异常")
    return f"{label} · {core}"[:120]


def catalog() -> dict:
    """给前端/配置页用的字典。"""
    return {
        "categories": [{"value": key, "label": value} for key, value in CATEGORY_5M1E.items()],
        "toCallType": dict(TO_CALL_TYPE),
        "defaultRole": dict(DEFAULT_ROLE),
        "keywords": {key: list(words) for key, words in CATEGORY_KEYWORDS.items()},
        "lineStopWords": list(LINE_STOP_WORDS),
    }


def all_keywords(categories: Iterable[str] | None = None) -> list[str]:
    keys = [str(item).upper() for item in (categories or CATEGORY_KEYWORDS)]
    out: list[str] = []
    for key in keys:
        for word in CATEGORY_KEYWORDS.get(key, ()):
            if word not in out:
                out.append(word)
    return out


__all__ = [
    "CALL_TYPE_LABELS",
    "CATEGORY_5M1E",
    "CATEGORY_KEYWORDS",
    "CATEGORY_LABELS",
    "DEFAULT_ROLE",
    "DRAWING_WORDS",
    "FROM_CALL_TYPE",
    "LEVEL_WORDS",
    "LINE_STOP_WORDS",
    "TO_CALL_TYPE",
    "all_keywords",
    "call_type_of",
    "catalog",
    "category_of_call_type",
    "classify",
    "hit_keywords",
    "is_drawing",
    "is_line_stop",
    "keywords_of",
    "level_of",
    "normalize",
    "score",
    "title_of",
]
