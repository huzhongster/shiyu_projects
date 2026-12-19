# -*- coding: utf-8 -*-
"""
AI 人效价值分析 — 计算核心
============================
口径（与 config/ai_efficiency_config.json 一致）：

    人工等效工时(小时) = (AI 实际耗时 ms / 3_600_000) × 折算系数
    节省价值(元)       = 人工等效工时 × 工时单价

设计要点：
  - 配置热更新：按 mtime 缓存，改 config/ai_efficiency_config.json 即生效，
    历史记录不回溯（与 core/usage_tracker.load_pricing 同一套模式）。
  - 折算系数匹配优先级：by_skill → by_intent → by_endpoint → default。
  - 工时单价匹配优先级：labor_rate.rates[intent] → labor_rate.rates[skill]
    → labor_rate.default_hourly_rate。
  - 全部函数绝不抛异常：配置缺失/格式错误一律回退兜底值，人效统计
    绝不能阻断聊天主流程。
  - 本模块为纯计算层，不做任何 IO（除读配置外），不依赖数据库。

使用方式：
    from core.ai_efficiency import compute_savings, render_report_section

    savings = compute_savings(elapsed_ms=, intent=, endpoint=, source_type="conversation")
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger("deepagent_plc.ai_efficiency")

# ── 配置文件位置（与 llm_config.json 同目录） ──
_CONFIG_FILE = Path(__file__).resolve().parent.parent / "config" / "ai_efficiency_config.json"

# 耗时毫秒 → 小时 的换算基数
_MS_PER_HOUR = 3_600_000.0

# ── 兜底配置：仅当配置文件缺失或损坏时使用 ──
_DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": True,
    "currency": "CNY",
    "default_multiplier": 10.0,
    "min_elapsed_ms": 3000.0,
    "max_saved_hours": 40.0,
    "multipliers": {"default": 10.0, "by_intent": {}, "by_endpoint": {}, "by_skill": {}},
    "skill_whitelist": [],
    "skill_blacklist": [],
    "labor_rate": {"currency": "CNY", "default_hourly_rate": 80.0, "rates": {}},
    "aggregation": {"dedupe_tool_under_conversation": True},
}

# ── 由本模块负责统计的 source_type 取值 ──
SOURCE_CONVERSATION = "conversation"   # AI 对话（含子 Agent 分析）
SOURCE_TOOL = "tool"                   # 办公 Agent / 技能调用
SOURCE_SKILL = "skill"                 # 显式技能调用（手工上报）
SOURCE_REPORT = "report"               # 报告生成
VALID_SOURCE_TYPES = (SOURCE_CONVERSATION, SOURCE_TOOL, SOURCE_SKILL, SOURCE_REPORT)

# ============================================================
# 配置加载（mtime 热更新）
# ============================================================

_config_lock = threading.Lock()
_config_cache: dict[str, Any] | None = None
_config_mtime: float | None = None


def _env_bool(name: str) -> bool | None:
    """解析布尔型环境变量；未设置或无法识别时返回 None（表示不覆盖）。"""
    raw = os.getenv(name)
    if raw is None:
        return None
    val = raw.strip().lower()
    if val in ("1", "true", "yes", "on"):
        return True
    if val in ("0", "false", "no", "off"):
        return False
    return None


def _env_float(name: str) -> float | None:
    """解析浮点型环境变量；未设置或无法解析时返回 None（表示不覆盖）。"""
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _to_float(value: Any, fallback: float) -> float:
    """尽力把任意值转 float；失败回退 fallback。"""
    try:
        if value is None or isinstance(value, bool):
            return fallback
        return float(value)
    except (TypeError, ValueError):
        return fallback


def _merge_config(raw: dict[str, Any]) -> dict[str, Any]:
    """把用户配置合并到兜底配置之上（浅层 + 关键子节点深合并）。"""
    cfg: dict[str, Any] = json.loads(json.dumps(_DEFAULT_CONFIG))  # 深拷贝，隔离缓存
    if not isinstance(raw, dict):
        return cfg

    for key in ("enabled", "currency", "default_multiplier",
                "min_elapsed_ms", "max_saved_hours"):
        if key in raw:
            cfg[key] = raw[key]

    m = raw.get("multipliers")
    if isinstance(m, dict):
        cfg["multipliers"]["default"] = _to_float(
            m.get("default"), cfg["default_multiplier"])
        for sub in ("by_intent", "by_endpoint", "by_skill"):
            node = m.get(sub)
            if isinstance(node, dict):
                cfg["multipliers"][sub] = dict(node)

    for key in ("skill_whitelist", "skill_blacklist"):
        node = raw.get(key)
        if isinstance(node, list):
            cfg[key] = [str(x).strip() for x in node if str(x).strip()]

    lr = raw.get("labor_rate")
    if isinstance(lr, dict):
        cfg["labor_rate"]["default_hourly_rate"] = _to_float(
            lr.get("default_hourly_rate"), cfg["labor_rate"]["default_hourly_rate"])
        if lr.get("currency"):
            cfg["labor_rate"]["currency"] = str(lr["currency"])
        if isinstance(lr.get("rates"), dict):
            cfg["labor_rate"]["rates"] = dict(lr["rates"])

    agg = raw.get("aggregation")
    if isinstance(agg, dict) and "dedupe_tool_under_conversation" in agg:
        cfg["aggregation"]["dedupe_tool_under_conversation"] = bool(
            agg["dedupe_tool_under_conversation"])

    # ── 环境变量覆盖（最高优先级）──
    env_enabled = _env_bool("AI_EFFICIENCY_ENABLED")
    if env_enabled is not None:
        cfg["enabled"] = env_enabled
    env_dm = _env_float("AI_EFFICIENCY_DEFAULT_MULTIPLIER")
    if env_dm is not None:
        cfg["default_multiplier"] = env_dm
    env_hr = _env_float("AI_EFFICIENCY_HOURLY_RATE")
    if env_hr is not None:
        cfg["labor_rate"]["default_hourly_rate"] = env_hr
    env_min = _env_float("AI_EFFICIENCY_MIN_ELAPSED_MS")
    if env_min is not None:
        cfg["min_elapsed_ms"] = env_min
    env_max = _env_float("AI_EFFICIENCY_MAX_SAVED_HOURS")
    if env_max is not None:
        cfg["max_saved_hours"] = env_max
    if os.getenv("AI_EFFICIENCY_CURRENCY"):
        cfg["currency"] = os.environ["AI_EFFICIENCY_CURRENCY"].strip()

    # 规范化：倍数/单价必须为正数，否则用兜底
    cfg["default_multiplier"] = max(_to_float(cfg["default_multiplier"], 10.0), 0.0)
    cfg["min_elapsed_ms"] = max(_to_float(cfg["min_elapsed_ms"], 0.0), 0.0)
    cfg["max_saved_hours"] = max(_to_float(cfg["max_saved_hours"], 40.0), 0.0)
    base = cfg["default_multiplier"] or 1.0
    for sub in ("by_intent", "by_endpoint", "by_skill"):
        cfg["multipliers"][sub] = {
            str(k): max(_to_float(v, base), 0.0)
            for k, v in (cfg["multipliers"].get(sub) or {}).items()
        }
    cfg["multipliers"]["default"] = max(
        _to_float(cfg["multipliers"].get("default"), base), 0.0) or base
    cfg["labor_rate"]["default_hourly_rate"] = max(
        _to_float(cfg["labor_rate"].get("default_hourly_rate"), 0.0), 0.0)
    cfg["labor_rate"]["rates"] = {
        str(k): max(_to_float(v, 0.0), 0.0)
        for k, v in (cfg["labor_rate"].get("rates") or {}).items()
    }
    return cfg


def load_efficiency_config(force: bool = False) -> dict[str, Any]:
    """读取人效配置（带 mtime 缓存，文件变更自动热加载）。

    文件结构见 config/ai_efficiency_config.json。读取失败时回退 _DEFAULT_CONFIG
    并记录告警——绝不抛异常。
    """
    global _config_cache, _config_mtime
    with _config_lock:
        try:
            mtime = _CONFIG_FILE.stat().st_mtime if _CONFIG_FILE.exists() else None
        except OSError:
            mtime = None

        if not force and _config_cache is not None and mtime == _config_mtime:
            return _config_cache

        cfg = _merge_config(_DEFAULT_CONFIG)
        try:
            if _CONFIG_FILE.exists():
                raw = json.loads(_CONFIG_FILE.read_text(encoding="utf-8"))
                cfg = _merge_config(raw)
        except Exception as e:  # noqa: BLE001
            logger.warning("读取人效配置失败，使用兜底配置: %s", e)

        _config_cache = cfg
        _config_mtime = mtime
        return cfg


def is_enabled() -> bool:
    """人效统计总开关。"""
    try:
        return bool(load_efficiency_config().get("enabled", True))
    except Exception:  # noqa: BLE001
        return False


# ============================================================
# 折算系数 / 工时单价 匹配
# ============================================================

def estimate_multiplier(
    intent: str | None = None,
    endpoint: str | None = None,
    skill_name: str | None = None,
) -> tuple[float, str]:
    """估算折算系数。

    优先级：by_skill → by_intent → by_endpoint → default。
    返回 (系数, 命中键名)，如 (60.0, "skill:root-cause-analysis")。
    """
    cfg = load_efficiency_config()
    mult = cfg.get("multipliers") or {}
    try:
        if skill_name:
            hit = (mult.get("by_skill") or {}).get(str(skill_name).strip())
            if hit is not None:
                return float(hit), f"skill:{skill_name}"
        if intent:
            hit = (mult.get("by_intent") or {}).get(str(intent).strip())
            if hit is not None:
                return float(hit), f"intent:{intent}"
        if endpoint:
            by_ep = mult.get("by_endpoint") or {}
            ep = str(endpoint).strip()
            # 精确匹配优先，其次去查询串，再次子串包含
            if ep in by_ep:
                return float(by_ep[ep]), f"endpoint:{ep}"
            ep_clean = ep.split("?", 1)[0].rstrip("/")
            if ep_clean in by_ep:
                return float(by_ep[ep_clean]), f"endpoint:{ep_clean}"
            for key in sorted(by_ep, key=len, reverse=True):
                if key and key in ep:
                    return float(by_ep[key]), f"endpoint:{key}"
    except Exception as e:  # noqa: BLE001
        logger.debug("折算系数匹配异常，回退默认: %s", e)
    return float(mult.get("default") or cfg.get("default_multiplier") or 1.0), "default"


def get_hourly_rate(
    intent: str | None = None,
    skill_name: str | None = None,
) -> tuple[float, str]:
    """获取工时单价（元/小时）。

    优先级：rates[intent] → rates[skill] → default_hourly_rate。
    返回 (单价, 命中键名)。
    """
    cfg = load_efficiency_config()
    lr = cfg.get("labor_rate") or {}
    rates = lr.get("rates") or {}
    try:
        if intent and str(intent).strip() in rates:
            return float(rates[str(intent).strip()]), f"intent:{intent}"
        if skill_name and str(skill_name).strip() in rates:
            return float(rates[str(skill_name).strip()]), f"skill:{skill_name}"
    except Exception as e:  # noqa: BLE001
        logger.debug("工时单价匹配异常，回退默认: %s", e)
    return float(lr.get("default_hourly_rate") or 0.0), "default"


def is_skill_counted(skill_name: str | None) -> bool:
    """判断某个技能是否计入人效统计（办公 Agent 计数范围）。

    blacklist 优先级最高（剔除只读查询类）；
    whitelist 非空时，仅其中的技能计入。
    """
    if not skill_name:
        return False
    name = str(skill_name).strip()
    if not name:
        return False
    try:
        cfg = load_efficiency_config()
        blacklist = cfg.get("skill_blacklist") or []
        whitelist = cfg.get("skill_whitelist") or []
        # 支持「父技能/子路径」形态，如 "caiwuzhushou/scripts" 命中 "caiwuzhushou"
        for blk in blacklist:
            if blk and (name == blk or name.startswith(f"{blk}/")):
                return False
        if not whitelist:
            return True
        for wl in whitelist:
            if wl and (name == wl or name.startswith(f"{wl}/")):
                return True
        return False
    except Exception as e:  # noqa: BLE001
        logger.debug("技能白名单判断异常，默认不计入: %s", e)
        return False


# ============================================================
# 人效计算
# ============================================================

def compute_savings(
    ai_elapsed_ms: float | None,
    *,
    intent: str | None = None,
    endpoint: str | None = None,
    skill_name: str | None = None,
    source_type: str = SOURCE_CONVERSATION,
) -> dict[str, Any] | None:
    """计算一次 AI 协作的人效节省。

    公式：
        等效工时(小时) = (ai_elapsed_ms / 3_600_000) × 折算系数
        节省价值(元)   = 等效工时 × 工时单价

    返回 None 表示本次不计入（功能关闭 / 耗时无效 / 低于 min_elapsed_ms /
    技能不在白名单）。返回 dict 结构：
        {saved_hours, saved_value, currency, multiplier, multiplier_key,
         hourly_rate, rate_key, ai_elapsed_ms, source_type, capped}

    绝不抛异常——任何异常都降级为 None。
    """
    try:
        cfg = load_efficiency_config()
        if not cfg.get("enabled", True):
            return None

        # 技能类计数需通过白名单
        if source_type in (SOURCE_TOOL, SOURCE_SKILL) and not is_skill_counted(skill_name):
            return None

        try:
            elapsed = float(ai_elapsed_ms or 0)
        except (TypeError, ValueError):
            return None
        if elapsed <= 0:
            return None

        min_ms = float(cfg.get("min_elapsed_ms") or 0)
        if elapsed < min_ms:
            return None

        multiplier, mult_key = estimate_multiplier(intent, endpoint, skill_name)
        hourly_rate, rate_key = get_hourly_rate(intent, skill_name)

        saved_hours = (elapsed / _MS_PER_HOUR) * multiplier

        # 封顶：防异常值（如超长会话、事件循环误算）污染统计
        max_hours = float(cfg.get("max_saved_hours") or 0)
        capped = bool(max_hours > 0 and saved_hours > max_hours)
        if capped:
            saved_hours = max_hours

        saved_value = saved_hours * hourly_rate

        return {
            "saved_hours": round(saved_hours, 4),
            "saved_value": round(saved_value, 4),
            "currency": cfg.get("currency", "CNY"),
            "multiplier": round(multiplier, 4),
            "multiplier_key": mult_key,
            "hourly_rate": round(hourly_rate, 4),
            "rate_key": rate_key,
            "ai_elapsed_ms": round(elapsed, 2),
            "source_type": source_type if source_type in VALID_SOURCE_TYPES else SOURCE_CONVERSATION,
            "capped": capped,
        }
    except Exception as e:  # noqa: BLE001
        logger.warning("人效计算失败（已跳过本次统计）: %s", e)
        return None


def format_savings_line(savings: dict[str, Any] | None) -> str:
    """把单次人效结果格式化为一行提示文案（供「本次节省 X 小时」使用）。

    例：本次节省 3.33 小时（约 ¥400.00）
    """
    if not savings:
        return ""
    hours = float(savings.get("saved_hours") or 0)
    value = float(savings.get("saved_value") or 0)
    currency = savings.get("currency") or "CNY"
    symbol = "¥" if currency == "CNY" else f"{currency} "
    return f"本次节省 {hours:.2f} 小时（约 {symbol}{value:,.2f}）"


# ============================================================
# 报告章节渲染（供产线 / OEE 报告末尾附加）
# ============================================================

def render_report_section(
    summary: dict[str, Any] | None,
    *,
    title: str = "AI 人效价值分析",
    level: int = 2,
    note: str | None = None,
) -> str:
    """把汇总数据渲染为 Markdown 章节，供追加到分析报告末尾。

    summary 支持（缺失键按 0 处理）：
        total_events, total_saved_hours, total_saved_value, currency,
        avg_multiplier, start_date, end_date, by_intent, by_skill

    by_intent / by_skill 为 [{dimension_value, event_count, saved_hours, saved_value}]
    形态的列表。无数据时返回空字符串（调用方据此跳过追加）。
    """
    if not summary:
        return ""
    try:
        events = int(summary.get("total_events") or 0)
        hours = float(summary.get("total_saved_hours") or 0)
        value = float(summary.get("total_saved_value") or 0)
        if events <= 0 and hours <= 0:
            return ""

        currency = summary.get("currency") or "CNY"
        symbol = "¥" if currency == "CNY" else f"{currency} "
        prefix = "#" * max(int(level), 1)
        lines: list[str] = ["", prefix + " " + title, ""]

        period = ""
        if summary.get("start_date") or summary.get("end_date"):
            period = f"统计区间：{summary.get('start_date') or '-'} ~ {summary.get('end_date') or '-'}　"
        lines.append(
            f"{period}本区间内 AI 累计完成 **{events}** 次协作，"
            f"等效节省人工工时 **{hours:,.2f}** 小时，"
            f"折合价值约 **{symbol}{value:,.2f}**。"
        )
        lines.append("")

        avg_mult = summary.get("avg_multiplier")
        if avg_mult:
            lines.append(f"> 口径：人工等效工时 = AI 实际耗时 × 折算系数（本区间平均系数 "
                         f"{float(avg_mult):.2f}）；单价取值见 `config/ai_efficiency_config.json`。")
            lines.append("")

        # ── 按意图/技能下钻 ──
        for label, key in (("按分析类型", "by_intent"), ("按技能", "by_skill")):
            rows = summary.get(key) or []
            rows = [r for r in rows if r]
            if not rows:
                continue
            lines.append(f"**{label}**")
            lines.append("")
            lines.append("| 类型 | 次数 | 节省工时(h) | 节省价值 |")
            lines.append("| --- | ---: | ---: | ---: |")
            for r in rows[:10]:
                lines.append(
                    f"| {r.get('dimension_value') or '-'} "
                    f"| {int(r.get('event_count') or 0)} "
                    f"| {float(r.get('saved_hours') or 0):,.2f} "
                    f"| {symbol}{float(r.get('saved_value') or 0):,.2f} |"
                )
            lines.append("")

        if note:
            lines.append(f"> {note}")
            lines.append("")

        lines.append("*人效数据由 AI 人效价值分析模块自动生成*")
        return "\n".join(lines) + "\n"
    except Exception as e:  # noqa: BLE001
        logger.warning("人效章节渲染失败（已跳过）: %s", e)
        return ""


def get_aggregation_dedupe() -> bool:
    """是否启用「技能不与会话重复计工时」的去重口径（默认 True）。"""
    try:
        agg = load_efficiency_config().get("aggregation") or {}
        return bool(agg.get("dedupe_tool_under_conversation", True))
    except Exception:  # noqa: BLE001
        return True


def describe_config() -> dict[str, Any]:
    """导出一份可安全暴露给前端的口径说明（不含敏感信息）。"""
    cfg = load_efficiency_config()
    return {
        "enabled": bool(cfg.get("enabled", True)),
        "currency": cfg.get("currency", "CNY"),
        "default_multiplier": cfg.get("default_multiplier"),
        "min_elapsed_ms": cfg.get("min_elapsed_ms"),
        "max_saved_hours": cfg.get("max_saved_hours"),
        "multipliers": cfg.get("multipliers"),
        "labor_rate": cfg.get("labor_rate"),
        "skill_whitelist": cfg.get("skill_whitelist"),
        "skill_blacklist": cfg.get("skill_blacklist"),
        "dedupe_tool_under_conversation": get_aggregation_dedupe(),
        "formula": "saved_hours = ai_elapsed_ms / 3600000 * multiplier; saved_value = saved_hours * hourly_rate",
    }
