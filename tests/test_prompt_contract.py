# -*- coding: utf-8 -*-
"""tests/test_prompt_contract.py —— 提示词与真实工具契约的一致性守卫。

这些文案直接进模型上下文；过期的“时序库固定覆盖某几天”“ts_query 用 entity”
会让 Agent 按错误契约调用工具，表现为大量无意义重试。用测试把已知的坑钉住。
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


STALE_TS_CLAIMS = (
    "2026-08-07",
    "2026-08-07 ~ 2026-08-13",
    "2026-08-07 ~ 08-13",
    "演示库覆盖 2026-08-07",
    "演示库只有 7 天",
    "共 7 天",
)


def test_system_main_describes_real_tool_contract() -> None:
    text = (ROOT / "prompts" / "system_main.py").read_text(encoding="utf-8")
    assert "只有 2026-08-13" not in text
    for needle in STALE_TS_CLAIMS:
        assert needle not in text, f"system_main.py 仍包含过期时序口径：{needle}"
    assert "`ts_query` 的 `entity`" not in text
    assert "ambiguous_device" in text
    assert "devices" in text
    assert "MIN(ts)" in text and "MAX(ts)" in text


def test_subagent_prompts_have_no_stale_one_day_claims() -> None:
    prompt_dir = ROOT / "subagents" / "prompts"
    stale = ("只有 2026-08-13 一天", "144,000", "537 个", "15 个设备码",
             *STALE_TS_CLAIMS)
    for path in sorted(prompt_dir.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        for needle in stale:
            assert needle not in text, f"{path.name} 仍包含过期口径：{needle}"


def test_qa_suggestions_do_not_hardcode_stale_ts_dates() -> None:
    for rel in ("services/qa.py",
                "fronted/jac_poc_web/src/config/askSuggests.js"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        for needle in ("2026-08-07", "08-13", "08-09", "08-11", "08-12",
                       "08-10", "7 天"):
            assert needle not in text, f"{rel} 仍包含固定日期/7 天建议：{needle}"
