# -*- coding: utf-8 -*-
"""
LLM 用量追踪器
==============
请求级 token 用量采集 + 计价工具。

架构：
  - RequestUsageContext: 通过 ContextVar 绑定到当前请求（asyncio 并发安全），
    记录该请求累计的真实 token 用量（含 DeepSeek prompt cache 命中/未命中细分）。
  - TokenUsageMiddleware: LangChain AgentMiddleware，挂在 create_deep_agent 的
    middleware 列表后，对主 Agent + 全部 SubAgent 的每次模型调用统一采集。
  - load_pricing / calculate_cost: 读取 config/llm_config.json 的 pricing 节，
    在查询时点估算费用（改价热生效，历史账单不回溯）。

用法（端点内）：
    ctx = start_request_tracking(user_id=..., endpoint="/chat")
    try:
        ...  # agent 调用，TokenUsageMiddleware 自动累加
    finally:
        snap = snapshot_usage(ctx)

注意：
  - ContextVar 里存的是「可变对象引用」。LangGraph 内部为子 Agent 创建的
    asyncio Task 会拷贝上下文，但对象本身的变更（+=）跨 Task 可见，
    因此累加逻辑即使在 SubAgent 的 Task 内执行也能正确聚合。
  - 所有采集逻辑都做防御性 getattr，绝不能因统计而中断模型调用。
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from core.paths import CONFIG_DIR

logger = logging.getLogger("changcheng_agent.usage_tracker")

# ── 定价配置文件位置（与 core.llm_runtime._load_llm_config 同源） ──
_PRICING_FILE = CONFIG_DIR / "llm_config.json"


# ============================================================
# 请求级用量聚合
# ============================================================

@dataclass
class RequestUsageContext:
    """单次 HTTP 请求的 LLM 用量聚合器（跨主 Agent + 全部 SubAgent 累加）。"""

    request_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    user_id: int | None = None          # 未登录（匿名）为 None，落库时明细 NULL / 聚合 0 哨兵
    username: str | None = None
    endpoint: str = ""                  # /chat / /chat/stream / /api/approve / /recommended_questions
    model: str | None = None
    thread_id: str | None = None
    intent: str | None = None
    tenant_id: str | None = None
    start_time: float = field(default_factory=time.monotonic)

    # ── 累计 token 用量 ──
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cache_hit_tokens: int = 0           # DeepSeek prompt cache 命中部分（计费远低于未命中）
    cache_miss_tokens: int = 0
    llm_call_count: int = 0

    # ── 记录的模型名集合（明细可事后细查） ──
    models_seen: list[str] = field(default_factory=list)

    # ── 工具/技能调用记录（供 AI 人效价值分析按技能下钻）──
    # 结构: 技能名 -> 累计耗时(ms)；同一技能多次调用累加
    skills_seen: dict[str, float] = field(default_factory=dict)
    # 内部用: run_id -> monotonic 起始时刻（不参与序列化）
    _tool_started: dict[str, float] = field(default_factory=dict, repr=False)

    def elapsed_ms(self) -> float:
        return round((time.monotonic() - self.start_time) * 1000, 2)

    # ── 工具调用计时（配合 server.py 事件循环调用）──

    def note_tool_start(self, run_id: str | None, name: str | None = None) -> None:
        """记录一次工具调用开始（run_id 优先，缺省用工具名兜底）。"""
        key = str(run_id or name or "")
        if key:
            self._tool_started[key] = time.monotonic()

    def note_tool_end(
        self,
        run_id: str | None = None,
        name: str | None = None,
        elapsed_ms: float | None = None,
    ) -> float:
        """记录一次工具调用结束，累加该技能耗时。返回本次耗时(ms)。

        该数据用于「AI 人效价值分析」的技能维度下钻（source_type=skill）；
        在去重口径下不会重复计入人效总量。
        """
        key = str(run_id or name or "")
        duration = elapsed_ms
        if duration is None:
            started = self._tool_started.pop(key, None)
            duration = (time.monotonic() - started) * 1000 if started else 0.0
        else:
            self._tool_started.pop(key, None)
        duration = round(float(duration), 2)
        if name:
            self.skills_seen[name] = round(self.skills_seen.get(name, 0.0) + duration, 2)
        return duration


# 当前请求的用量上下文（None 表示不在被追踪的请求中，例如后台调度器）
_current_usage: ContextVar[RequestUsageContext | None] = ContextVar("llm_request_usage", default=None)


def start_request_tracking(
    user_id: int | None = None,
    username: str | None = None,
    endpoint: str = "",
    model: str | None = None,
    thread_id: str | None = None,
    intent: str | None = None,
    tenant_id: str | None = None,
) -> RequestUsageContext:
    """在请求入口调用：创建并绑定请求级用量聚合器。

    必须在调用 agent.astream_events / ainvoke 之前执行，
    这样 LangGraph 内部创建的 Task 拷贝上下文时才能带上该值。
    """
    ctx = RequestUsageContext(
        user_id=user_id,
        username=username,
        endpoint=endpoint,
        model=model,
        thread_id=thread_id,
        intent=intent,
        tenant_id=tenant_id,
    )
    _current_usage.set(ctx)
    return ctx


def get_current_usage() -> RequestUsageContext | None:
    """获取当前请求绑定的用量上下文（无则 None）。"""
    return _current_usage.get()


def snapshot_usage(ctx: RequestUsageContext | None = None) -> dict[str, Any]:
    """将用量上下文导出为可序列化 dict（用于响应体 / 归档 metadata / 落库）。"""
    ctx = ctx or _current_usage.get()
    if ctx is None:
        return {}
    return {
        "request_id": ctx.request_id,
        "model": ctx.model,
        "models_seen": list(ctx.models_seen),
        "prompt_tokens": ctx.prompt_tokens,
        "completion_tokens": ctx.completion_tokens,
        "total_tokens": ctx.total_tokens,
        "cache_hit_tokens": ctx.cache_hit_tokens,
        "cache_miss_tokens": ctx.cache_miss_tokens,
        "llm_call_count": ctx.llm_call_count,
    }


# ============================================================
# 从模型响应中提取 usage（防御性，兼容多种返回形态）
# ============================================================

def _usage_candidates(response: Any) -> list[Any]:
    """把各种返回形态摊平成「真正带 usage 的消息对象」列表。

    langchain 1.x 的 ``AgentMiddleware.awrap_model_call`` 拿到的不是 AIMessage，
    而是 ``ModelResponse``——一个只有 ``result: list[BaseMessage]`` 和
    ``structured_response`` 的包装对象，**自身没有** usage_metadata /
    response_metadata。若直接对它取属性会永远拿到 None，导致用量恒为 0。

    因此这里做一次「向下钻取」：凡是自身不带 usage 的包装对象，就顺着
    ``result`` / ``generations`` / ``message`` 往下找，直到找到带 usage 的叶子。
    """
    found: list[Any] = []
    seen: set[int] = set()

    def _has_usage(obj: Any) -> bool:
        if isinstance(getattr(obj, "usage_metadata", None), dict):
            return True
        rm = getattr(obj, "response_metadata", None)
        return isinstance(rm, dict) and isinstance(rm.get("token_usage"), dict)

    def _visit(obj: Any, depth: int = 0) -> None:
        if obj is None or depth > 4 or id(obj) in seen:
            return
        seen.add(id(obj))
        if _has_usage(obj):
            found.append(obj)
            return
        for attr in ("result", "generations", "message"):
            child = getattr(obj, attr, None)
            if child is None or child is obj:
                continue
            if isinstance(child, (list, tuple)):
                for item in child:
                    if isinstance(item, (list, tuple)):
                        for sub in item:
                            _visit(sub, depth + 1)
                    else:
                        _visit(item, depth + 1)
            else:
                _visit(child, depth + 1)
            return

    if isinstance(response, (list, tuple)):
        for item in response:
            _visit(item)
    else:
        _visit(response)
    return found


def _extract_usage(response: Any) -> dict[str, int] | None:
    """从 AIMessage / ModelResponse 中提取真实 token 用量（多候选自动累加）。

    返回 {prompt, completion, total, cache_hit, cache_miss} 或 None。
    """
    candidates = _usage_candidates(response)
    if not candidates:
        return None

    agg = {"prompt": 0, "completion": 0, "total": 0, "cache_hit": 0, "cache_miss": 0}
    hit = False
    for cand in candidates:
        one = _extract_usage_one(cand)
        if one is None:
            continue
        hit = True
        for key in agg:
            agg[key] += one[key]
    return agg if hit else None


def _extract_usage_one(response: Any) -> dict[str, int] | None:
    """从单个消息对象中提取真实 token 用量。

    优先级：
      1. usage_metadata（langchain-core 标准字段，
         {input_tokens, output_tokens, total_tokens,
          input_token_details: {cached_tokens / cache_read}}）
      2. response_metadata["token_usage"]（OpenAI 兼容原始字段，
         DeepSeek 额外含 prompt_cache_hit_tokens / prompt_cache_miss_tokens）
    返回 {prompt, completion, total, cache_hit, cache_miss} 或 None。
    """
    if response is None:
        return None

    prompt = completion = total = -1
    cache_hit = cache_miss = 0

    # ── 1) langchain 标准 usage_metadata ──
    um = getattr(response, "usage_metadata", None)
    if isinstance(um, dict):
        prompt = int(um.get("input_tokens", 0) or 0)
        completion = int(um.get("output_tokens", 0) or 0)
        total = int(um.get("total_tokens", (prompt + completion)) or 0)
        details = um.get("input_token_details")
        if isinstance(details, dict):
            # langchain-core 用 cached_tokens；部分适配器用 cache_read
            cache_hit = int(
                (details.get("cached_tokens") or details.get("cache_read") or 0) or 0
            )

    # ── 2) OpenAI/DeepSeek 原始 token_usage（补充缓存细分） ──
    rm = getattr(response, "response_metadata", None)
    if isinstance(rm, dict):
        tu = rm.get("token_usage")
        if isinstance(tu, dict):
            if prompt < 0:
                prompt = int(tu.get("prompt_tokens", 0) or 0)
            if completion < 0:
                completion = int(tu.get("completion_tokens", 0) or 0)
            if total <= 0:
                total = int(tu.get("total_tokens", 0) or 0)
            # DeepSeek 专有：缓存命中/未命中 prompt tokens
            if tu.get("prompt_cache_hit_tokens") is not None:
                cache_hit = int(tu.get("prompt_cache_hit_tokens", 0) or 0)
            if tu.get("prompt_cache_miss_tokens") is not None:
                cache_miss = int(tu.get("prompt_cache_miss_tokens", 0) or 0)

    if prompt < 0 and completion < 0:
        return None  # 两个来源都没有 usage

    if prompt < 0:
        prompt = 0
    if completion < 0:
        completion = 0
    if total <= 0:
        total = prompt + completion
    if cache_hit <= 0 and prompt > 0:
        cache_hit = 0
    # 未命中 = 输入 - 命中（DeepSeek 未返回 miss 字段时兜底推算）
    if cache_miss <= 0:
        cache_miss = max(prompt - cache_hit, 0)

    return {
        "prompt": prompt,
        "completion": completion,
        "total": total,
        "cache_hit": cache_hit,
        "cache_miss": cache_miss,
    }


def record_model_response(response: Any) -> None:
    """将一次模型调用的 usage 累加进当前请求上下文（无上下文则静默跳过）。"""
    ctx = _current_usage.get()
    if ctx is None:
        return
    try:
        usage = _extract_usage(response)
        if usage is None:
            return
        ctx.prompt_tokens += usage["prompt"]
        ctx.completion_tokens += usage["completion"]
        ctx.total_tokens += usage["total"]
        ctx.cache_hit_tokens += usage["cache_hit"]
        ctx.cache_miss_tokens += usage["cache_miss"]
        ctx.llm_call_count += 1
        # 记录实际产生用量的模型名（供明细追溯）；与 usage 一样需先摊平包装对象
        model_name = None
        for cand in _usage_candidates(response):
            rm = getattr(cand, "response_metadata", None)
            if isinstance(rm, dict):
                model_name = rm.get("model_name") or rm.get("model")
            if not model_name:
                model_name = getattr(cand, "model", None)
            if model_name:
                break
        if model_name and model_name not in ctx.models_seen:
            ctx.models_seen.append(str(model_name))
            if ctx.model is None:
                ctx.model = str(model_name)
    except Exception as e:  # noqa: BLE001
        logger.debug("token 用量采集失败（忽略）: %s", e)


# ============================================================
# LangChain AgentMiddleware：模型调用统一埋点
# ============================================================

try:
    from langchain.agents.middleware.types import AgentMiddleware, ModelRequest, ModelResponse

    class TokenUsageMiddleware(AgentMiddleware):
        """每次模型调用结束后读取真实 usage 并累加到当前请求上下文。

        与 _DeepSeekTextOnlyMiddleware 同链挂载在 create_deep_agent 的
        middleware 列表，主 Agent 与全部 SubAgent 均经过此处。
        任何异常都不得影响模型调用本身。
        """

        async def awrap_model_call(
            self,
            request: ModelRequest,
            handler,
        ) -> ModelResponse:
            response = await handler(request)
            record_model_response(response)
            return response

except ImportError:  # langchain 版本差异兜底：中间件不可用时退化为空类
    class TokenUsageMiddleware:  # type: ignore[no-redef]
        """占位中间件（langchain 版本不支持 AgentMiddleware 时）。"""

        def __class_getitem__(cls, item):  # pragma: no cover
            return cls


_token_usage_middleware = TokenUsageMiddleware()
logger.info("TokenUsageMiddleware 已创建")


# ============================================================
# 计价：config/llm_config.json 的 pricing 节（查询时点估算）
# ============================================================

_pricing_lock = threading.Lock()
_pricing_cache: dict[str, Any] | None = None
_pricing_mtime: float | None = None

# 兜底单价（元 / 百万 tokens），仅当配置文件缺失 pricing 节时使用
_DEFAULT_PRICING: dict[str, Any] = {
    "currency": "CNY",
    "default": {
        "prompt_per_million": 2.0,
        "completion_per_million": 8.0,
        "cache_hit_per_million": 0.2,
    },
}


def load_pricing(force: bool = False) -> dict[str, Any]:
    """读取定价配置（带 mtime 缓存，文件变更自动热加载）。

    结构示例：
        {
          "pricing": {
            "currency": "CNY",
            "models": {
              "deepseek-v4-flash": {"prompt_per_million": 2.0, ...},
              ...
            },
            "default": {"prompt_per_million": 2.0, ...}
          }
        }
    """
    global _pricing_cache, _pricing_mtime
    with _pricing_lock:
        try:
            mtime = _PRICING_FILE.stat().st_mtime if _PRICING_FILE.exists() else None
        except OSError:
            mtime = None

        if not force and _pricing_cache is not None and mtime == _pricing_mtime:
            return _pricing_cache

        pricing: dict[str, Any] = dict(_DEFAULT_PRICING)
        try:
            raw = json.loads(_PRICING_FILE.read_text(encoding="utf-8"))
            node = raw.get("pricing")
            if isinstance(node, dict):
                merged_default = dict(_DEFAULT_PRICING["default"])
                merged_default.update(node.get("default") or {})
                pricing = {
                    "currency": node.get("currency", "CNY"),
                    "models": node.get("models") or {},
                    "default": merged_default,
                }
        except Exception as e:  # noqa: BLE001
            logger.warning("读取定价配置失败，使用兜底单价: %s", e)

        _pricing_cache = pricing
        _pricing_mtime = mtime
        return pricing


def get_model_pricing(model: str | None) -> tuple[dict[str, Any], str]:
    """按模型名匹配单价条目，返回 (条目, 命中键名)。

    供应商回显的模型名未必等于配置名——例如配置 ``deepseek-v4-flash``，
    DeepSeek 在 response_metadata 里回显 ``deepseek-flash``。因此依次尝试：
      1. 配置键包含于模型名（最长优先）
      2. 模型名包含于配置键
      3. 按 ``-``/``_``/``.`` 切分后取共同 token 最多的键（至少 1 个）
    全部未命中才回落到 default 单价。
    """
    pricing = load_pricing()
    models: dict[str, Any] = pricing.get("models") or {}
    if not model:
        return pricing["default"], "default"

    for key in sorted(models, key=len, reverse=True):
        if key and key in model:
            return models[key], key
    for key in sorted(models, key=len, reverse=True):
        if key and model in key:
            return models[key], key

    tokens = {t for t in model.replace("_", "-").replace(".", "-").split("-") if t}
    best_key, best_score = "", 0
    for key in models:
        key_tokens = {t for t in key.replace("_", "-").replace(".", "-").split("-") if t}
        score = len(tokens & key_tokens)
        if score > best_score:
            best_key, best_score = key, score
    if best_key and best_score > 0:
        return models[best_key], best_key

    return pricing["default"], "default"


def calculate_cost(
    prompt_tokens: int,
    completion_tokens: int,
    cache_hit_tokens: int = 0,
    model: str | None = None,
) -> dict[str, Any]:
    """按当前单价估算费用（查询时点估算，改价热生效、历史不回溯）。

    公式：
        输入费用 = (prompt - cache_hit) * prompt单价/M + cache_hit * 缓存单价/M
        输出费用 = completion * 输出单价/M

    返回 {currency, prompt_cost, completion_cost, cache_discount, total_cost,
          pricing_key, rates}（金额保留 6 位小数）。
    """
    entry, key = get_model_pricing(model)
    p_rate = float(entry.get("prompt_per_million", 0) or 0)
    c_rate = float(entry.get("completion_per_million", 0) or 0)
    h_rate = float(entry.get("cache_hit_per_million", p_rate) or 0)

    prompt_tokens = max(int(prompt_tokens or 0), 0)
    completion_tokens = max(int(completion_tokens or 0), 0)
    cache_hit_tokens = min(max(int(cache_hit_tokens or 0), 0), prompt_tokens)

    # 未命中部分按标准输入价，命中部分按缓存价
    miss = prompt_tokens - cache_hit_tokens
    miss_cost = miss * p_rate / 1_000_000
    hit_cost = cache_hit_tokens * h_rate / 1_000_000
    prompt_cost = miss_cost + hit_cost
    completion_cost = completion_tokens * c_rate / 1_000_000
    # 缓存折扣：命中部分本应按标准输入价支付、实际按缓存价支付的差额
    cache_discount = cache_hit_tokens * (p_rate - h_rate) / 1_000_000 if h_rate < p_rate else 0.0

    return {
        "currency": load_pricing().get("currency", "CNY"),
        "prompt_cost": round(prompt_cost, 6),
        "completion_cost": round(completion_cost, 6),
        "cache_discount": round(cache_discount, 6),
        "total_cost": round(prompt_cost + completion_cost, 6),
        "pricing_key": key,
        "rates": {
            "prompt_per_million": p_rate,
            "completion_per_million": c_rate,
            "cache_hit_per_million": h_rate,
        },
    }
