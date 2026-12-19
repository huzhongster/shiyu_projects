# -*- coding: utf-8 -*-
"""tests/test_locale.py —— 请求级语言上下文（离线，不连库不联网）。

钉住的不变量：

* ``Accept-Language`` 解析：浏览器发 ``en-US,en;q=0.9,zh-CN;q=0.8`` 必须选 en；
  没发头必须回落 ``zh-CN``（老前端/脚本行为与改造前一致）。
* ``ContextVar`` 用 ``token`` 复原：不复原会让下一个请求继承上一个请求的语言。
* 英文请求下：进度文案、``tr()``、LLM 语言指令都要切成英文；
  中文请求下**不能**追加语言指令（多一句话就是多一份 token 与噪声）。
* 包络 ``meta.lang`` 与响应头 ``Content-Language`` 回显当前语言，供前端/排障断言。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core import locale as L
from core.chat_runtime import build_messages


# ============================================================
# 解析
# ============================================================
@pytest.mark.parametrize(
    "header,expect",
    [
        (None, L.ZH),
        ("", L.ZH),
        ("en-US", L.EN),
        ("en", L.EN),
        ("en-GB,en;q=0.9", L.EN),
        ("en-US,en;q=0.9,zh-CN;q=0.8", L.EN),
        ("zh-CN,zh;q=0.9,en;q=0.8", L.ZH),
        ("zh-TW", L.ZH),
        ("fr-FR", L.ZH),
        # q 权重高的要赢，与出现顺序无关
        ("zh-CN;q=0.3,en;q=0.7", L.EN),
        # 畸形 q 值不应抛异常
        ("en;q=abc", L.EN),
    ],
)
def test_parse_accept_language(header, expect):
    assert L.parse_accept_language(header) == expect


def test_normalize_lang():
    assert L.normalize_lang("EN_us") == L.EN
    assert L.normalize_lang(" zh ") == L.ZH
    assert L.normalize_lang(None) == L.ZH
    assert L.normalize_lang("ja-JP") == L.ZH


# ============================================================
# 上下文
# ============================================================
def test_contextvar_set_and_reset():
    assert L.get_current_lang() == L.ZH
    token = L.set_current_lang("en-US")
    try:
        assert L.get_current_lang() == L.EN
        assert L.is_english() is True
        assert L.tr("中文", "English") == "English"
    finally:
        L.reset_current_lang(token)
    assert L.get_current_lang() == L.ZH
    assert L.is_english() is False
    assert L.tr("中文", "English") == "中文"


def test_reset_accepts_none():
    L.reset_current_lang(None)  # 不应抛异常
    assert L.get_current_lang() == L.ZH


def test_language_instruction_only_when_english():
    assert L.language_instruction() == ""
    token = L.set_current_lang(L.EN)
    try:
        text = L.language_instruction()
        assert "English" in text
        assert "[SYSTEM LANGUAGE INSTRUCTION]" in text
    finally:
        L.reset_current_lang(token)


# ============================================================
# 进度文案
# ============================================================
def test_tool_and_subagent_labels_follow_language():
    from prompts.tools import (
        SUBAGENT_LABELS,
        SUBAGENT_LABELS_EN,
        TOOL_LABELS,
        TOOL_LABELS_EN,
        subagent_label,
        tool_label,
    )

    # 键集必须一致，否则某一种语言会掉到兜底文案
    assert set(TOOL_LABELS_EN) == set(TOOL_LABELS)
    assert set(SUBAGENT_LABELS_EN) == set(SUBAGENT_LABELS)

    assert tool_label("mes_sql") == TOOL_LABELS["mes_sql"]
    assert subagent_label("query_router") == SUBAGENT_LABELS["query_router"]

    token = L.set_current_lang(L.EN)
    try:
        assert tool_label("mes_sql") == TOOL_LABELS_EN["mes_sql"]
        assert subagent_label("query_router") == SUBAGENT_LABELS_EN["query_router"]
        # 未知工具名的兜底也要是英文
        assert tool_label("no_such_tool").isascii()
        assert subagent_label("no_such_agent").isascii()
    finally:
        L.reset_current_lang(token)


# ============================================================
# 消息组装
# ============================================================
def test_build_messages_appends_instruction_in_english():
    token = L.set_current_lang(L.EN)
    try:
        msgs = build_messages(None, "Cpk 最低的点位是哪个？")
    finally:
        L.reset_current_lang(token)
    assert len(msgs) == 1
    content = msgs[0].content
    assert content.startswith("Cpk 最低的点位是哪个？")
    assert "[SYSTEM LANGUAGE INSTRUCTION]" in content


def test_build_messages_plain_in_chinese():
    msgs = build_messages([{"role": "user", "content": "hi"}], "继续")
    assert [m.content for m in msgs] == ["hi", "继续"]


# ============================================================
# 包络 / 响应头
# ============================================================
def test_meta_carries_lang():
    from routes.api_v1.envelope import meta_of

    assert meta_of()["lang"] == L.ZH
    token = L.set_current_lang(L.EN)
    try:
        assert meta_of()["lang"] == L.EN
    finally:
        L.reset_current_lang(token)


def test_health_echoes_content_language(server_module):
    """``/health`` 必须永不 500，适合当中间件的活体探针。"""
    client = TestClient(server_module.app)
    zh = client.get("/health", headers={"Accept-Language": "zh-CN"})
    en = client.get("/health", headers={"Accept-Language": "en-US,en;q=0.9"})
    assert zh.status_code == 200 and en.status_code == 200
    assert zh.headers.get("content-language") == L.ZH
    assert en.headers.get("content-language") == L.EN
    # 中间件必须复原上下文，否则同进程后续请求会串味
    assert L.get_current_lang() == L.ZH
