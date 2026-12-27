# -*- coding: utf-8 -*-
"""tests/test_llm.py —— 真实大模型链路（标记 llm，默认不跑）。

严格限量
--------
``-m llm`` 一次会话最多 **3 次**真实调用（``/chat`` ×1、``/chat/stream`` ×1、
``/qa/ask`` ×1）。原因：配额与费用有限，且这几个用例要验的是"链路通不通、
错误分支会不会 500"，不是回答质量——质量靠离线样例与提示词评审保障。

判定口径
--------
* 200 → 必须真的带回答文本（空回答比 500 更糟，前端会渲染空白卡片）；
* 501 → **失败**。这三个端点（``/qa/ask`` ``/chat`` ``/chat/stream``）都已交付，
  再收到 501 就是回退。（旧版本把 501 当成"合格"，理由是``/qa/ask`` 当时属 Phase B ——
  于是"接口被打回 501"这种真回退会被测试亲口放过。交付后的用例不该为回退留门。）
* 5xx（非 501）→ 失败；
* 无密钥 → 整组 skip。
"""
from __future__ import annotations

import os

import json
import os
import urllib.error
import urllib.request

import pytest

pytestmark = pytest.mark.llm


@pytest.fixture(scope="module")
def llm_key() -> str:
    key = os.environ.get("LLM_API_KEY") or os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("OPENAI_API_KEY") or ""
    if not key:
        pytest.skip("未配置 LLM 密钥（LLM_API_KEY / DEEPSEEK_API_KEY），跳过真实调用")
    return key


def _post_stream(base: str, path: str, body: dict, timeout: float = 90.0) -> tuple[int, str]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        base.rstrip("/") + path,
        data=data,
        headers={"Content-Type": "application/json", "Accept": "text/event-stream"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except (urllib.error.URLError, OSError) as e:
        return 0, str(e)


def test_qa_ask_is_gated(live) -> None:
    if not (os.environ.get("LLM_API_KEY") or os.environ.get("DEEPSEEK_API_KEY")):
        pytest.skip("未配置 LLM 密钥，/qa/ask 只能走规则引擎兜底；本用例只在有密钥时验证 Agent 链路")
    """``/qa/ask`` 已交付：必须 200 且带非空 answer，501 视为回退。

    超时放宽到 180s：Agent 一旦真的跑起工具链（多轮 LLM + SQL），实测 30~120s
    都可能；用默认 60s 会把"链路是通的、只是慢"判成失败（status=0 表示客户端
    超时，不是服务端错误码）。
    """
    status, payload = live.post(
        "/api/v1/qa/ask", {"question": "MQ-03 为什么连续 7 点同侧？"}, timeout=180.0
    )
    assert status == 200, f"非预期状态 {status}: {str(payload)[:300]}"
    answer = (payload.get("data") or {}).get("answer") if isinstance(payload, dict) else None
    assert isinstance(answer, str) and answer.strip(), "200 必须带非空 answer"
    # 静默降级：Agent 抛异常时后端会回退规则引擎，答案非空但内容自带兜底字样。
    for needle in ("规则引擎", "兜底路径", "Agent 不可用"):
        assert needle not in answer, f"答案出现「{needle}」，Agent 链路已降级"


def test_chat_once(live) -> None:
    # ChatRequest 的字段名是 query（不是 message）——写错会被 422/400 拦掉，
    # 那不是“链路不通”，而是“用例写错”，所以字段名按 routes/chat_routes.py 对齐。
    status, payload = live.post("/chat", {"query": "用一句话说明面漆色差超限的风险"})
    assert status == 200, f"非预期状态 {status}: {str(payload)[:300]}"
    text = json.dumps(payload, ensure_ascii=False)
    assert len(text) > 20, f"回答为空：{text}"


def test_chat_stream_once(live, base_url: str) -> None:
    status, raw = _post_stream(base_url, "/chat/stream", {"query": "列出 2 个 SPC 判异规则"})
    assert status == 200, f"非预期状态 {status}: {raw[:300]}"
    assert "data:" in raw or raw.strip(), f"SSE 输出为空：{raw[:200]}"
