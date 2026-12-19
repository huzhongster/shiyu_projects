#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AI 人效价值分析 — 测试脚本
============================
覆盖范围：
    A. 计算核心 core/ai_efficiency.py
        A1. estimate_multiplier 优先级（by_skill > by_intent > by_endpoint > default）
        A2. get_hourly_rate 优先级（intent > skill > default）
        A3. is_skill_counted 白/黑名单 + 「父技能/子路径」前缀匹配
        A4. compute_savings 公式、min_elapsed_ms 过滤、max_saved_hours 封顶、
            无效入参降级、source_type 归一化
        A5. format_savings_line / render_report_section 文案与空数据兜底
        A6. describe_config 结构、get_aggregation_dedupe
    B. 数据访问层 ai_efficiency/repo.py
        B1. is_primary_source 去重口径语义
        B2. query_by_dimension 非法维度抛 ValueError（不触库）
    C. 路由辅助函数 routes/ai_efficiency_routes.py
        C1. _parse_date / _resolve_range 参数校验
        C2. _is_admin / _resolve_target_user_id 权限收敛
    D. 端到端写读自检（默认跳过，需 --db 显式开启）
        D1. 写入会话级 + 技能级记录 → 查 summary / by-skill / 会话溯源 → 清理

使用方式：
    python -m pytest test_ai_efficiency.py -v     # 单元测试（不写库）
    python -m pytest test_ai_efficiency.py -v --db # 追加端到端写读自检（写库后自动清理）
    python test_ai_efficiency.py                  # 直接运行（等价于 pytest 模式）
"""

from __future__ import annotations

import os
import sys
import uuid
from datetime import date, timedelta
from pathlib import Path

# 确保项目根在 sys.path 中
PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest

from core.ai_efficiency import (
    SOURCE_CONVERSATION,
    SOURCE_REPORT,
    SOURCE_SKILL,
    VALID_SOURCE_TYPES,
    compute_savings,
    describe_config,
    estimate_multiplier,
    format_savings_line,
    get_aggregation_dedupe,
    get_hourly_rate,
    is_skill_counted,
    load_efficiency_config,
    render_report_section,
)

# 测试用常量
TEST_USER_ID = 999999999
TEST_THREAD_PREFIX = "__pytest_ai_eff__"
_MS_PER_HOUR = 3_600_000.0

# 写库自检开关（导入期求值）：仅 "python test_ai_efficiency.py --db" 或环境变量开启。
# 注意：pytest 会把未知的 --db 当成错误参数，所以 pytest 模式请用环境变量开启。
_DB_ENABLED = os.getenv("AI_EFFICIENCY_TEST_DB") == "1" or "--db" in sys.argv


def _cfg() -> dict:
    """读取当前生效配置（不缓存），供断言推导期望值，避免硬编码脆弱断言。"""
    return load_efficiency_config(force=True)


# ============================================================
# A1. estimate_multiplier 优先级
# ============================================================

class TestEstimateMultiplier:
    def test_skill_wins_over_intent_and_endpoint(self):
        cfg = _cfg()
        by_skill = (cfg.get("multipliers") or {}).get("by_skill") or {}
        by_intent = (cfg.get("multipliers") or {}).get("by_intent") or {}
        skill, intent = "capacity-analysis", "oee"
        assert skill in by_skill, "前置条件：capacity-analysis 应在 by_skill 中"
        assert intent in by_intent, "前置条件：oee 应在 by_intent 中"

        mult, key = estimate_multiplier(intent, "/chat", skill)
        assert key == f"skill:{skill}", f"应命中技能维度，实际 {key}"
        assert mult == float(by_skill[skill])
        # 同时存在 by_intent 命中项，确保命中的确实是技能维度系数
        assert mult == float(by_skill[skill])
        assert float(by_intent[intent]) != 0

    def test_intent_wins_over_endpoint(self):
        cfg = _cfg()
        by_intent = (cfg.get("multipliers") or {}).get("by_intent") or {}
        assert "root_cause" in by_intent

        mult, key = estimate_multiplier("root_cause", "/chat")
        assert key == "intent:root_cause"
        assert mult == float(by_intent["root_cause"])

    def test_endpoint_used_when_no_skill_or_intent(self):
        cfg = _cfg()
        by_ep = (cfg.get("multipliers") or {}).get("by_endpoint") or {}
        assert "/chat" in by_ep

        mult, key = estimate_multiplier(None, "/chat")
        assert key == "endpoint:/chat"
        assert mult == float(by_ep["/chat"])

    def test_endpoint_strips_query_string(self):
        _, key = estimate_multiplier(None, "/chat?thread_id=abc")
        # 允许精确匹配或去查询串后匹配，二者都不应回落到 default
        assert key.startswith("endpoint:"), f"应命中 endpoint，实际 {key}"

    def test_default_fallback_when_nothing_matches(self):
        cfg = _cfg()
        mult, key = estimate_multiplier("no-such-intent", "/no-such-endpoint")
        assert key == "default"
        assert mult == float(
            (cfg.get("multipliers") or {}).get("default") or cfg.get("default_multiplier")
        )

    def test_no_args_returns_default(self):
        _, key = estimate_multiplier()
        assert key == "default"

    def test_unknown_skill_falls_through_to_intent(self):
        cfg = _cfg()
        by_intent = (cfg.get("multipliers") or {}).get("by_intent") or {}
        mult, key = estimate_multiplier("oee", "/chat", "skill-does-not-exist")
        assert key == "intent:oee"
        assert mult == float(by_intent["oee"])


# ============================================================
# A2. get_hourly_rate 优先级
# ============================================================

class TestGetHourlyRate:
    def test_intent_rate_hit(self):
        cfg = _cfg()
        rates = (cfg.get("labor_rate") or {}).get("rates") or {}
        if not rates:
            pytest.skip("配置未设置 labor_rate.rates")
        some_intent = next(iter(rates))
        rate, key = get_hourly_rate(some_intent, None)
        assert key == f"intent:{some_intent}"
        assert rate == float(rates[some_intent])

    def test_default_rate_when_no_match(self):
        cfg = _cfg()
        default = float((cfg.get("labor_rate") or {}).get("default_hourly_rate") or 0.0)
        rate, key = get_hourly_rate("no-such-intent", "no-such-skill")
        assert key == "default"
        assert rate == default

    def test_no_args_returns_default(self):
        rate, key = get_hourly_rate()
        assert key == "default"
        assert rate >= 0.0


# ============================================================
# A3. is_skill_counted 白/黑名单
# ============================================================

class TestIsSkillCounted:
    def test_empty_or_none_not_counted(self):
        assert is_skill_counted(None) is False
        assert is_skill_counted("") is False
        assert is_skill_counted("   ") is False

    def test_whitelisted_skill_counted(self):
        cfg = _cfg()
        wl = cfg.get("skill_whitelist") or []
        if not wl:
            pytest.skip("配置未设置 skill_whitelist")
        assert is_skill_counted(wl[0]) is True

    def test_whitelist_child_path_matches_parent(self):
        cfg = _cfg()
        wl = cfg.get("skill_whitelist") or []
        if not wl:
            pytest.skip("配置未设置 skill_whitelist")
        assert is_skill_counted(f"{wl[0]}/scripts") is True

    def test_blacklist_takes_priority(self):
        cfg = _cfg()
        bl = cfg.get("skill_blacklist") or []
        if not bl:
            pytest.skip("配置未设置 skill_blacklist")
        assert is_skill_counted(bl[0]) is False
        # 子路径同样被剔除
        assert is_skill_counted(f"{bl[0]}/scripts") is False

    def test_blacklisted_readonly_skill_never_counted(self):
        # 只读查询类技能必须被排除，否则会把「查数据」算成高价值产出
        for name in ("mysql-skill", "text2sql", "db_fetch"):
            assert is_skill_counted(name) is False, f"{name} 不应计入人效"

    def test_non_whitelisted_skill_not_counted(self):
        cfg = _cfg()
        wl = cfg.get("skill_whitelist") or []
        if not wl:
            pytest.skip("白名单为空时表示全部计入，跳过")
        assert is_skill_counted("definitely-not-whitelisted-skill-xyz") is False


# ============================================================
# A4. compute_savings 公式与保护性规则
# ============================================================

class TestComputeSavings:
    def test_none_when_disabled(self, monkeypatch):
        monkeypatch.setattr(
            "core.ai_efficiency.load_efficiency_config",
            lambda force=False: {"enabled": False},
        )
        assert compute_savings(600_000, intent="oee") is None

    def test_none_for_invalid_elapsed(self):
        assert compute_savings(None) is None
        assert compute_savings(0) is None
        assert compute_savings(-1000) is None
        assert compute_savings("not-a-number") is None

    def test_none_below_min_elapsed_ms(self):
        cfg = _cfg()
        min_ms = float(cfg.get("min_elapsed_ms") or 0)
        if min_ms <= 1:
            pytest.skip("min_elapsed_ms 过小，无法验证过滤")
        assert compute_savings(min_ms - 1, intent="oee") is None
        assert compute_savings(min_ms, intent="oee") is not None

    def test_formula_consistency(self):
        elapsed = 600_000  # 10 分钟
        s = compute_savings(elapsed, intent="oee", endpoint="/chat")
        assert s is not None

        mult, mult_key = estimate_multiplier("oee", "/chat")
        rate, rate_key = get_hourly_rate("oee")
        exact_hours = elapsed / _MS_PER_HOUR * mult

        assert s["multiplier"] == round(mult, 4)
        assert s["multiplier_key"] == mult_key
        assert s["hourly_rate"] == round(rate, 4)
        assert s["rate_key"] == rate_key
        # 若未封顶，工时与价值应符合公式（实现先按未四舍五入的工时算价值再落库，
        # 因此价值用容差比较，而不是按已四舍五入的工时精确复算）
        if not s["capped"]:
            assert s["saved_hours"] == round(exact_hours, 4)
            assert abs(s["saved_value"] - exact_hours * rate) < 0.01
            assert abs(s["saved_value"] - s["saved_hours"] * rate) < 0.01

    def test_skill_priority_reflected(self):
        s = compute_savings(600_000, intent="chat", endpoint="/chat", skill_name="capacity-analysis")
        assert s is not None
        assert s["multiplier_key"] == "skill:capacity-analysis"
        assert s["source_type"] == SOURCE_CONVERSATION

    def test_capping_applied_for_huge_elapsed(self):
        cfg = _cfg()
        max_hours = float(cfg.get("max_saved_hours") or 0)
        if max_hours <= 0:
            pytest.skip("未启用 max_saved_hours 封顶")

        # 构造一个必然超过封顶的耗时
        mult, _ = estimate_multiplier("root_cause")
        huge_ms = int(max_hours * 1.2 / mult * _MS_PER_HOUR) + 1_000_000
        s = compute_savings(huge_ms, intent="root_cause")
        assert s is not None
        assert s["capped"] is True
        assert s["saved_hours"] == round(max_hours, 4)
        assert s["saved_value"] == round(max_hours * s["hourly_rate"], 4)

    def test_skill_source_filtered_by_whitelist(self):
        # 黑名单技能以 skill 身份上报时必须被丢弃
        assert compute_savings(
            600_000, skill_name="mysql-skill", source_type=SOURCE_SKILL
        ) is None

    def test_skill_source_counted_for_whitelisted(self):
        s = compute_savings(
            600_000, skill_name="capacity-analysis", source_type=SOURCE_SKILL
        )
        assert s is not None
        assert s["source_type"] == SOURCE_SKILL

    def test_source_conversation_not_skill_filtered(self):
        # conversation 来源即使携带黑名单技能名也不应被技能白名单拦截
        s = compute_savings(
            600_000, intent="oee", skill_name="mysql-skill",
            source_type=SOURCE_CONVERSATION,
        )
        assert s is not None

    def test_invalid_source_type_normalized(self):
        s = compute_savings(600_000, intent="oee", source_type="bogus-type")
        assert s is not None
        assert s["source_type"] == SOURCE_CONVERSATION

    def test_report_source_preserved(self):
        s = compute_savings(600_000, intent="capacity", source_type=SOURCE_REPORT)
        assert s is not None
        assert s["source_type"] == SOURCE_REPORT
        assert SOURCE_REPORT in VALID_SOURCE_TYPES

    def test_never_raises(self, monkeypatch):
        # 计算过程中任何异常都应降级为 None，绝不抛出
        def _boom(*_a, **_kw):
            raise RuntimeError("boom")

        monkeypatch.setattr("core.ai_efficiency.estimate_multiplier", _boom)
        assert compute_savings(600_000, intent="oee") is None

    def test_returns_all_documented_keys(self):
        s = compute_savings(600_000, intent="oee", endpoint="/chat")
        assert s is not None
        for key in (
            "saved_hours", "saved_value", "currency", "multiplier", "multiplier_key",
            "hourly_rate", "rate_key", "ai_elapsed_ms", "source_type", "capped",
        ):
            assert key in s, f"缺少字段 {key}"


# ============================================================
# A5. 文案 / 报告章节渲染
# ============================================================

class TestFormatting:
    def test_format_savings_line_empty(self):
        assert format_savings_line(None) == ""
        assert format_savings_line({}) == ""

    def test_format_savings_line_content(self):
        s = compute_savings(600_000, intent="oee")
        assert s is not None
        line = format_savings_line(s)
        assert line.startswith("本次节省 ")
        assert "小时" in line
        assert s["currency"] in line or "¥" in line
        assert f"{s['saved_hours']:.2f}" in line

    def test_render_report_section_empty(self):
        assert render_report_section(None) == ""
        assert render_report_section({}) == ""
        assert render_report_section({"total_events": 0, "total_saved_hours": 0}) == ""

    def test_render_report_section_basic(self):
        md = render_report_section(
            {
                "total_events": 12,
                "total_saved_hours": 36.5,
                "total_saved_value": 4380.0,
                "currency": "CNY",
                "avg_multiplier": 40.0,
                "start_date": "2026-09-01",
                "end_date": "2026-09-14",
                "by_intent": [
                    {"dimension_value": "oee", "event_count": 6,
                     "saved_hours": 20.0, "saved_value": 2400.0},
                ],
                "by_skill": [
                    {"dimension_value": "capacity-analysis", "event_count": 4,
                     "saved_hours": 10.0, "saved_value": 1200.0},
                ],
            },
            note="测试备注",
        )
        assert md
        assert "## AI 人效价值分析" in md
        assert "12" in md and "36.50" in md and "4,380.00" in md
        assert "2026-09-01" in md and "2026-09-14" in md
        assert "按分析类型" in md and "按技能" in md
        assert "oee" in md and "capacity-analysis" in md
        assert "测试备注" in md

    def test_render_report_section_custom_title_and_level(self):
        md = render_report_section(
            {"total_events": 1, "total_saved_hours": 1.0, "total_saved_value": 100.0},
            title="人效小结", level=3,
        )
        assert "### 人效小结" in md
        assert md.count("# 人效小结") == 1, "标题层级应只渲染一次"

    def test_render_report_section_handles_missing_keys(self):
        md = render_report_section({"total_events": 3})
        assert md
        assert "3" in md

    def test_render_report_section_limits_table_rows(self):
        rows = [
            {"dimension_value": f"k{i}", "event_count": 1,
             "saved_hours": 1.0, "saved_value": 100.0}
            for i in range(25)
        ]
        md = render_report_section(
            {"total_events": 25, "total_saved_hours": 25.0,
             "total_saved_value": 2500.0, "by_intent": rows}
        )
        assert "k9" in md       # 第 10 行可见
        assert "k10" not in md  # 第 11 行被截断

    def test_render_report_section_never_raises(self):
        # 脏数据不应抛异常，只返回空串
        assert render_report_section({"total_events": "abc"}) == ""


# ============================================================
# A6. describe_config / get_aggregation_dedupe
# ============================================================

class TestDescribeConfig:
    def test_shape(self):
        d = describe_config()
        for key in (
            "enabled", "currency", "default_multiplier", "min_elapsed_ms",
            "max_saved_hours", "multipliers", "labor_rate",
            "skill_whitelist", "skill_blacklist",
            "dedupe_tool_under_conversation", "formula",
        ):
            assert key in d, f"describe_config 缺少字段 {key}"

    def test_hourly_rate_nested_under_labor_rate(self):
        d = describe_config()
        assert "default_hourly_rate" not in d, "单价应嵌套在 labor_rate 下，避免重复口径"
        assert (d.get("labor_rate") or {}).get("default_hourly_rate") is not None

    def test_formula_text(self):
        d = describe_config()
        assert "3600000" in d["formula"]

    def test_dedupe_is_bool(self):
        assert isinstance(get_aggregation_dedupe(), bool)
        assert describe_config()["dedupe_tool_under_conversation"] == get_aggregation_dedupe()


# ============================================================
# B. 数据访问层（不触库部分）
# ============================================================

class TestRepoPure:
    def test_is_primary_source_semantics(self):
        from ai_efficiency.repo import is_primary_source

        if get_aggregation_dedupe():
            assert is_primary_source(SOURCE_CONVERSATION) is True
            assert is_primary_source(SOURCE_REPORT) is True
            assert is_primary_source(SOURCE_SKILL) is False
            assert is_primary_source("tool") is False
        else:
            # 去重关闭时全部来源都计入总量
            for st in VALID_SOURCE_TYPES:
                assert is_primary_source(st) is True

    def test_anonymous_sentinel_is_zero(self):
        from ai_efficiency.repo import ANONYMOUS_USER_ID
        assert ANONYMOUS_USER_ID == 0

    def test_valid_dimensions(self):
        from ai_efficiency.repo import VALID_DIMENSIONS
        assert set(VALID_DIMENSIONS) == {"all", "intent", "skill", "source"}

    def test_order_by_whitelist_blocks_injection(self):
        from ai_efficiency.repo import ORDER_BY_WHITELIST
        assert "created_at" in ORDER_BY_WHITELIST
        assert "saved_hours" in ORDER_BY_WHITELIST
        for bad in ("1; DROP TABLE x", "(SELECT 1)", "password"):
            assert bad not in ORDER_BY_WHITELIST

    def test_query_by_dimension_invalid_raises(self):
        from ai_efficiency.repo import query_by_dimension

        with pytest.raises(ValueError):
            query_by_dimension("not-a-dimension", date.today(), date.today())


# ============================================================
# C. 路由辅助函数（参数校验 / 权限收敛）
# ============================================================

class TestRouteHelpers:
    def test_parse_date_valid(self):
        from routes.ai_efficiency_routes import _parse_date
        assert _parse_date("2026-09-14", "start_date") == date(2026, 9, 14)

    def test_parse_date_invalid_raises_400(self):
        from fastapi import HTTPException
        from routes.ai_efficiency_routes import _parse_date

        with pytest.raises(HTTPException) as ei:
            _parse_date("2026/09/14", "start_date")
        assert ei.value.status_code == 400
        assert "start_date" in ei.value.detail

    def test_resolve_range_defaults_to_recent_window(self):
        from routes.ai_efficiency_routes import _resolve_range

        start, end = _resolve_range(None, None, default_days=30)
        assert end == date.today()
        assert (end - start).days == 29

    def test_resolve_range_start_only(self):
        from routes.ai_efficiency_routes import _resolve_range

        start, end = _resolve_range("2026-09-01", None)
        assert start == date(2026, 9, 1)
        assert end == date.today()

    def test_resolve_range_end_only(self):
        from routes.ai_efficiency_routes import _resolve_range

        start, end = _resolve_range(None, "2026-09-14", default_days=30)
        assert end == date(2026, 9, 14)
        assert start == date(2026, 9, 14) - timedelta(days=29)

    def test_resolve_range_inverted_raises_400(self):
        from fastapi import HTTPException
        from routes.ai_efficiency_routes import _resolve_range

        with pytest.raises(HTTPException) as ei:
            _resolve_range("2026-09-14", "2026-09-01")
        assert ei.value.status_code == 400

    def test_resolve_range_too_long_raises_400(self):
        from fastapi import HTTPException
        from routes.ai_efficiency_routes import _resolve_range

        with pytest.raises(HTTPException) as ei:
            _resolve_range("2020-01-01", "2026-09-14")
        assert ei.value.status_code == 400

    def test_is_admin(self):
        from routes.ai_efficiency_routes import _is_admin
        assert _is_admin({"role": "admin"}) is True
        assert _is_admin({"role": "ADMIN"}) is True
        assert _is_admin({"role": "user"}) is False
        assert _is_admin({}) is False

    def test_resolve_target_user_id_converges_for_non_admin(self):
        from routes.ai_efficiency_routes import _resolve_target_user_id

        # 非 admin 即使显式传入他人 user_id 也被强制改写为自己
        assert _resolve_target_user_id({"role": "user", "user_id": 7}, 42) == 7
        # admin 可自由指定，None 表示全部
        assert _resolve_target_user_id({"role": "admin"}, 42) == 42
        assert _resolve_target_user_id({"role": "admin"}, None) is None

    def test_router_paths_registered(self):
        from routes.ai_efficiency_routes import router

        paths = {r.path for r in router.routes}
        expected = {
            "/api/ai-efficiency/summary",
            "/api/ai-efficiency/overview",
            "/api/ai-efficiency/timeline",
            "/api/ai-efficiency/by-intent",
            "/api/ai-efficiency/by-skill",
            "/api/ai-efficiency/by-source",
            "/api/ai-efficiency/by-user",
            "/api/ai-efficiency/records",
            "/api/ai-efficiency/conversation/{thread_id}",
            "/api/ai-efficiency/config",
        }
        assert expected <= paths, f"缺失路由: {expected - paths}"


# ============================================================
# D. 端到端写读自检（需 --db，写库后自动清理）
# ============================================================

@pytest.mark.skipif(
    not _DB_ENABLED,
    reason="需设置环境变量 AI_EFFICIENCY_TEST_DB=1（或直接运行 python test_ai_efficiency.py --db）才执行写库自检",
)
class TestDatabaseRoundTrip:
    thread_id = f"{TEST_THREAD_PREFIX}{uuid.uuid4().hex[:8]}"

    def _cleanup(self):
        try:
            from core.config_manager import get_connection

            conn = get_connection()
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "DELETE FROM ai_efficiency_record WHERE thread_id = %s OR user_id = %s",
                        (self.thread_id, TEST_USER_ID),
                    )
                    cur.execute(
                        "DELETE FROM ai_efficiency_daily WHERE user_id = %s",
                        (TEST_USER_ID,),
                    )
                conn.commit()
            finally:
                conn.close()
        except Exception:
            pass

    def test_write_read_roundtrip(self):
        from ai_efficiency.repo import (
            query_by_dimension,
            query_conversation_efficiency,
            query_records,
            query_summary,
            save_efficiency_record,
        )

        self._cleanup()
        try:
            today = date.today()
            conv_ms, skill_ms = 600_000.0, 120_000.0
            conv = compute_savings(
                conv_ms, intent="oee", endpoint="/chat", source_type=SOURCE_CONVERSATION
            )
            assert conv is not None
            skill = compute_savings(
                skill_ms, endpoint="/chat", skill_name="capacity-analysis",
                source_type=SOURCE_SKILL,
            )
            assert skill is not None

            base = dict(
                user_id=TEST_USER_ID, username="pytest", endpoint="/chat",
                thread_id=self.thread_id, currency=conv["currency"],
            )
            ok1 = save_efficiency_record({
                **base, **conv, "event_id": f"{self.thread_id}-conv",
                "intent": "oee", "skill_name": None, "status": "ok",
            })
            ok2 = save_efficiency_record({
                **base, **skill, "event_id": f"{self.thread_id}-skill",
                "intent": None, "skill_name": "capacity-analysis", "status": "ok",
            })
            assert ok1 and ok2

            # 幂等：重复写入同一 event_id 不应重复累计
            save_efficiency_record({
                **base, **conv, "event_id": f"{self.thread_id}-conv",
                "intent": "oee", "skill_name": None, "status": "ok",
            })

            summary = query_summary(today, today, TEST_USER_ID)
            assert summary["total_events"] == 1, "主记录去重后应只有 1 条计入总量"
            assert abs(summary["total_ai_elapsed_ms"] - conv_ms) < 1.0

            if get_aggregation_dedupe():
                # 技能记录不计入总量，但可按技能维度下钻查到
                by_skill = query_by_dimension("skill", today, today, TEST_USER_ID)
                assert any(
                    r["dimension_value"] == "capacity-analysis" for r in by_skill
                ), "技能维度应能查到 capacity-analysis"

            detail = query_records(today, today, TEST_USER_ID, page=1, page_size=50)
            items, total = detail
            assert total == 2
            assert all(isinstance(it, dict) for it in items)

            conv_sum = query_conversation_efficiency(self.thread_id, TEST_USER_ID)
            assert conv_sum["thread_id"] == self.thread_id
            assert conv_sum["total_events"] == 2
        finally:
            self._cleanup()

    def test_failed_status_excluded_from_daily(self):
        from ai_efficiency.repo import query_summary, save_efficiency_record

        self._cleanup()
        try:
            today = date.today()
            base = dict(
                user_id=TEST_USER_ID, username="pytest", endpoint="/chat",
                thread_id=self.thread_id, intent="oee",
            )
            save_efficiency_record({
                **base,
                "event_id": f"{self.thread_id}-fail",
                "saved_hours": 0.0, "saved_value": 0.0,
                "ai_elapsed_ms": 900_000.0, "currency": "CNY",
                "status": "error",
            })
            summary = query_summary(today, today, TEST_USER_ID)
            # 可能仍存在其他事件，关键是失败记录不进入聚合
            assert summary["total_events"] == 0 or summary["total_ai_elapsed_ms"] < 900_000.0
        finally:
            self._cleanup()

    def test_query_by_user_survives_only_full_group_by(self):
        """回归测试：ORDER BY 引用的 username 必须被聚合包裹。

        MySQL 默认开启 ONLY_FULL_GROUP_BY，若 SELECT 中的 r.username 未被聚合，
        GROUP BY d.user_id 会报 errno 1055，导致 GET /api/ai-efficiency/by-user 500。
        """
        from ai_efficiency.repo import query_by_user

        rows = query_by_user(date.today() - timedelta(days=3650), date.today(), 5)
        assert isinstance(rows, list)
        assert len(rows) <= 5
        for r in rows:
            assert {"user_id", "username", "event_count", "saved_hours", "saved_value"} <= set(r)
            assert r["username"], "匿名用户应回退为占位名而非 None"
            assert r["event_count"] >= 0


# ============================================================
# 直接运行入口
# ============================================================

def main() -> int:
    """直接运行时等价于 pytest；附加 --db 时开启写库自检。"""
    if "--db" in sys.argv:
        print("[--db] 已开启写库自检（user_id=999999999，测试后自动清理）")
    return pytest.main(["-v", str(Path(__file__).name)])


if __name__ == "__main__":
    sys.exit(main())
