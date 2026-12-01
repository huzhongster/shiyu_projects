"""提示词装载器（``.md`` 文件 + ``{{占位符}}`` 替换）。

与参考工程 ``deepagent_plc/prompts/__init__.py`` 同一约定，但多做两件事：

1. **缓存**：提示词是只读资产，进程内只读一次盘。开发期改文件后重启即可；
2. **硬上限**：单个提示词超过 ``APP_AGENT_SKILL_MAX_CHARS`` 直接截断，
   防止误提交的超长文档把上下文预算吃光。
"""

from __future__ import annotations

import datetime as dt
from functools import lru_cache
from pathlib import Path
from typing import Mapping

from app.core.config import get_settings

PROMPTS_DIR = Path(__file__).resolve().parent

#: 每个 Agent 都会拿到的基础约束（与具体业务无关的「怎么做事」）
BASE_PROMPT = """你是「草莓工业 AI 小工单」系统里的生产管理 Agent。

工作原则（违反任一条都算错误回答）：
1. **先取数，再说话**。任何数字都必须来自工具返回，禁止估算、禁止编造。
   工具没返回的指标，就直接说「这项数据取不到」。
2. **可追溯**。每个结论后面用 ``[来源: <工具名或单据号>]`` 标注出处。
3. **不写业务表**。你只能产出「发现（finding）」和「建议（suggestion）」。
   派工、下发、关闭这类动作必须由人确认，你只负责把方案讲清楚。
4. **中文、短句、不客套**。车间管理者没有耐心看铺垫，先说结论再给依据。
5. 时间基准：``{{current_datetime}}``，时区 ``{{timezone}}``。
6. **文件系统只用来读规范**。``/skills/`` 下是作业规范，需要时读一次就够；
   不要用 ``ls`` / ``grep`` 在整个目录里找数据 —— 业务数据只能来自业务工具。
"""


def _cap(text: str) -> str:
    limit = int(get_settings().agent_skill_max_chars or 20_000)
    if limit > 0 and len(text) > limit:
        return text[:limit] + "\n\n…（内容超长已截断）"
    return text


@lru_cache(maxsize=32)
def _read(filename: str) -> str:
    path = PROMPTS_DIR / filename
    if not path.is_file():
        return ""
    return _cap(path.read_text(encoding="utf-8"))


def load_prompt(name: str, extra: Mapping[str, str] | None = None) -> str:
    """读取 ``<name>.md`` 并替换占位符。

    ``extra`` 里的键优先于内置的 ``current_datetime`` / ``timezone``。
    """
    body = _read(name if name.endswith(".md") else f"{name}.md")
    moment = dt.datetime.now()
    values: dict[str, str] = {
        "current_datetime": moment.strftime("%Y-%m-%d %H:%M:%S"),
        "timezone": get_settings().default_timezone,
        "date": moment.date().isoformat(),
    }
    if extra:
        values.update({str(k): str(v) for k, v in extra.items() if v is not None})
    for key, value in values.items():
        body = body.replace("{{" + key + "}}", value)
    return body


def compose(system: str, *parts: str) -> str:
    """按顺序拼接若干段提示词（空段自动跳过）。"""
    chunks = [chunk.strip() for chunk in (system, *parts) if chunk and chunk.strip()]
    return "\n\n---\n\n".join(chunks)


def reset_cache() -> None:
    """测试用：改了提示词文件后需要重新读盘。"""
    _read.cache_clear()


__all__ = ["PROMPTS_DIR", "BASE_PROMPT", "load_prompt", "compose", "reset_cache"]
