#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
DeepAgent PLC 测试客户端

用法：
    python test_client.py                          # 默认测试用例（同步 + 流式）
    python test_client.py "今天有什么故障？"          # 自定义同步查询
    python test_client.py --stream "今天有什么故障？"   # 自定义流式查询
    python test_client.py --both "今天有什么故障？"     # 先同步再流式    python test_client.py --recommended              # 测试推荐问题接口（默认两种类型）
    python test_client.py --recommended root_cause_analysis  # 指定类型"""

import sys
import requests
import json
import time
from typing import Any

BASE_URL = "http://localhost:8000"

# 默认测试用例
DEFAULT_QUERIES = [
    "统计V11-基准拍照工站的偏移量平均值",
]

# 默认流式测试用例
DEFAULT_STREAM_QUERIES = [
    "统计V11-基准拍照工站的偏移量平均值",
]


def health_check():
    """健康检查"""
    resp = requests.get(f"{BASE_URL}/health")
    print(f"[健康检查] {resp.json()}")
    print(f"  状态: {resp.json().get('status')}")
    print(f"  模型: {resp.json().get('model')}")
    print()


def print_response_summary(data: dict[str, Any]) -> None:
    """打印返回结果摘要"""
    print("[完整响应]", json.dumps(data, ensure_ascii=False, indent=2))
    print()
    print("[摘要]")
    print(f"  answer: {data.get('answer', '<no answer>')}")
    print(f"  status: {data.get('status', 'N/A')}")
    print(f"  intent: {data.get('intent', 'N/A')}")
    print(f"  elapsed_ms: {data.get('elapsed_ms', 'N/A')}")
    print(f"  tool_calls: {data.get('tool_calls', [])}")
    print(f"  llm_call_count: {data.get('llm_call_count', 0)}")
    print(f"  tool_call_count: {data.get('tool_call_count', 0)}")
    print(f"  event_count: {data.get('event_count', 0)}")
    print(f"  message_count: {data.get('message_count', 0)}")
    if data.get('debug_events'):
        print(f"  debug_events: {len(data['debug_events'])} items")
    print()


def chat(query: str):
    """发送对话请求"""
    print(f"[请求 sync] {query}")
    print("-" * 60)

    start = time.time()
    resp = requests.post(
        f"{BASE_URL}/chat",
        json={"query": query},
        timeout=600,  # 分析大日志可能需要较长时间
    )
    elapsed = time.time() - start

    try:
        data = resp.json()
    except ValueError:
        print("[错误] 无法解析JSON响应")
        print(resp.text)
        return

    print_response_summary(data)
    answer = data.get("answer", data.get("error", "未知响应"))
    intent = data.get("intent", "N/A")
    elapsed_ms = data.get("elapsed_ms", int(elapsed * 1000))

    print(answer)
    print("-" * 60)
    print(f"[完成 sync] 意图: {intent} | 耗时: {elapsed_ms}ms")
    print()


def process_sse_event(data_str: str) -> None:
    """解析并打印单个 SSE 事件"""
    try:
        payload = json.loads(data_str)
    except ValueError:
        print(f"[SSE] 非 JSON 数据: {data_str}")
        return

    event_type = payload.get("type", "unknown")
    print(f"[SSE] type={event_type}")
    for key, value in payload.items():
        if key == "type":
            continue
        print(f"  {key}: {value}")
    print()


def chat_stream(query: str):
    """发送流式对话请求，并实时打印服务端 SSE 输出"""
    print(f"[请求 stream] {query}")
    print("-" * 60)

    with requests.post(
        f"{BASE_URL}/chat/stream",
        json={"query": query},
        stream=True,
        timeout=600,
    ) as resp:
        print(f"[HTTP] status_code={resp.status_code}")
        if resp.status_code != 200:
            print(resp.text)
            return

        event_lines: list[str] = []
        for raw_line in resp.iter_lines(decode_unicode=True):
            if raw_line is None:
                continue
            line = raw_line.strip()
            if not line:
                if event_lines:
                    process_sse_event("\n".join(event_lines))
                    event_lines = []
                continue
            if line.startswith("data:"):
                event_lines.append(line[len("data:"):].strip())

        if event_lines:
            process_sse_event("\n".join(event_lines))

    print("-" * 60)
    print("[完成 stream]")
    print()


def test_recommended_questions(specific_type: str | None = None):
    """测试 /recommended_questions 接口（根因分析 & OEE 产能分析）

    Args:
        specific_type: 如果指定则只测该类型，否则两类都测
    """
    # 只支持这两种类型
    SUPPORTED_TYPES = {
        "root_cause_analysis": {
            "label": "根因分析",
            "aliases": ["根因", "报警"],
        },
        "capacity_analysis": {
            "label": "OEE 产能效益分析",
            "aliases": ["oee", "产能"],
        },
    }

    if specific_type:
        if specific_type not in SUPPORTED_TYPES:
            print(f"[错误] 不支持的类型 '{specific_type}'，支持: {list(SUPPORTED_TYPES.keys())}")
            return
        types_to_test = {specific_type: SUPPORTED_TYPES[specific_type]}
    else:
        types_to_test = SUPPORTED_TYPES

    passed = 0
    failed = 0

    for type_key, info in types_to_test.items():
        print(f"\n{'=' * 60}")
        print(f"  测试类型: {info['label']} ({type_key})")
        print(f"{'=' * 60}")

        # ── 测试1: 基本请求 (count=3) ──
        print(f"\n--- 测试1: {info['label']} 基本请求 (count=3) ---")
        resp = requests.post(
            f"{BASE_URL}/recommended_questions",
            json={"type": type_key, "count": 3},
            timeout=30,
        )
        ok = True
        if resp.status_code != 200:
            print(f"  ❌ HTTP {resp.status_code}: {resp.text[:200]}")
            ok = False
        else:
            data = resp.json()
            print(f"  HTTP 200 | success={data.get('success')} | type={data.get('type')} | count={len(data.get('questions', []))}")
            if data.get("success") and data.get("type") == type_key and len(data.get("questions", [])) == 3:
                for i, q in enumerate(data["questions"], 1):
                    print(f"  [{i}] [{q.get('category', 'N/A')}] {q.get('question', 'N/A')}")
            else:
                print(f"  ❌ 响应不符合预期: {json.dumps(data, ensure_ascii=False)[:300]}")
                ok = False
        if ok:
            passed += 1
        else:
            failed += 1

        # ── 测试2: 默认参数 (不传 type/count) ──
        print(f"\n--- 测试2: 默认参数（空 JSON） ---")
        resp = requests.post(
            f"{BASE_URL}/recommended_questions",
            json={},
            timeout=30,
        )
        ok = True
        if resp.status_code != 200:
            print(f"  ❌ HTTP {resp.status_code}")
            ok = False
        else:
            data = resp.json()
            print(f"  HTTP 200 | success={data.get('success')} | type={data.get('type')} | count={len(data.get('questions', []))}")
            if data.get("success") and len(data.get("questions", [])) == 5:
                print(f"  ✅ 默认 count=5 正常")
            else:
                print(f"  ❌ 默认参数异常")
                ok = False
        if ok:
            passed += 1
        else:
            failed += 1

        # ── 测试3: 中文别名 ──
        for alias in info["aliases"]:
            print(f"\n--- 测试3: 别名 '{alias}' → {type_key} ---")
            resp = requests.post(
                f"{BASE_URL}/recommended_questions",
                json={"type": alias, "count": 2},
                timeout=30,
            )
            ok = True
            if resp.status_code != 200:
                print(f"  ❌ HTTP {resp.status_code}")
                ok = False
            else:
                data = resp.json()
                resolved = data.get("type")
                if resolved == type_key and len(data.get("questions", [])) == 2:
                    print(f"  ✅ 别名 '{alias}' 正确解析为 '{resolved}'")
                else:
                    print(f"  ❌ 别名 '{alias}' 解析错误: 期望 {type_key}, 实际 {resolved}")
                    ok = False
            if ok:
                passed += 1
            else:
                failed += 1

        # ── 测试4: count 边界值 ──
        print(f"\n--- 测试4: count 边界值 (1 和 10) ---")
        for cnt in [1, 10]:
            resp = requests.post(
                f"{BASE_URL}/recommended_questions",
                json={"type": type_key, "count": cnt},
                timeout=30,
            )
            ok = True
            if resp.status_code != 200:
                print(f"  ❌ count={cnt} HTTP {resp.status_code}")
                ok = False
            else:
                data = resp.json()
                actual = len(data.get("questions", []))
                if actual == cnt:
                    print(f"  ✅ count={cnt} 返回 {actual} 条")
                else:
                    print(f"  ❌ count={cnt} 但返回了 {actual} 条")
                    ok = False
            if ok:
                passed += 1
            else:
                failed += 1

        # ── 测试5: 无效 count 被拒绝 ──
        print(f"\n--- 测试5: 无效 count 参数校验 ---")
        for bad_count, desc in [(-1, "负数"), (0, "零"), (11, "超出上限")]:
            resp = requests.post(
                f"{BASE_URL}/recommended_questions",
                json={"type": type_key, "count": bad_count},
                timeout=10,
            )
            ok = True
            if resp.status_code == 422:
                print(f"  ✅ count={desc} 正确返回 422")
            else:
                print(f"  ❌ count={desc} 期望 422, 实际 {resp.status_code}")
                ok = False
            if ok:
                passed += 1
            else:
                failed += 1

    # ── 通用异常测试 ──
    print(f"\n{'=' * 60}")
    print(f"  通用异常测试")
    print(f"{'=' * 60}")

    # 无效 type
    print(f"\n--- 异常: 无效 type ---")
    resp = requests.post(
        f"{BASE_URL}/recommended_questions",
        json={"type": "invalid_xyz", "count": 3},
        timeout=10,
    )
    if resp.status_code == 400:
        detail = resp.json().get("detail", "")
        print(f"  ✅ 返回 400: {detail[:100]}")
        passed += 1
    else:
        print(f"  ❌ 期望 400, 实际 {resp.status_code}")
        failed += 1

    # GET 请求被拒
    print(f"\n--- 异常: GET 请求 ---")
    resp = requests.get(f"{BASE_URL}/recommended_questions", timeout=10)
    if resp.status_code == 405:
        print(f"  ✅ 返回 405 Method Not Allowed")
        passed += 1
    else:
        print(f"  ❌ 期望 405, 实际 {resp.status_code}")
        failed += 1

    # ── 汇总 ──
    total = passed + failed
    print(f"\n{'=' * 60}")
    print(f"  /recommended_questions 测试汇总: {passed} 通过 / {failed} 失败（共 {total}）")
    print(f"{'=' * 60}")


def main():
    # 健康检查
    try:
        resp = requests.get(f"{BASE_URL}/health", timeout=5)
        print(f"[健康检查] 状态: {resp.json().get('status')}, 模型: {resp.json().get('model')}")
    except requests.ConnectionError:
        print("服务未就绪，请先启动: python server.py")
        sys.exit(1)

    # ── /recommended_questions 测试 ──
    if len(sys.argv) >= 2 and sys.argv[1] == "--recommended":
        specific_type = sys.argv[2] if len(sys.argv) > 2 else None
        test_recommended_questions(specific_type)
        return

    # 如果命令行传了参数，用参数作为查询
    if len(sys.argv) > 1:
        if sys.argv[1] == "--stream":
            query = " ".join(sys.argv[2:]) if len(sys.argv) > 2 else " ".join(DEFAULT_STREAM_QUERIES)
            chat_stream(query)
            return
        if sys.argv[1] == "--both":
            query = " ".join(sys.argv[2:]) if len(sys.argv) > 2 else " ".join(DEFAULT_QUERIES)
            chat(query)
            chat_stream(query)
            return

        query = " ".join(sys.argv[1:])
        chat(query)
        return

    # 否则执行默认同步和流式测试用例
    print("===== 同步接口测试 =====")
    for i, q in enumerate(DEFAULT_QUERIES, 1):
        print(f"===== 测试 #{i}/{len(DEFAULT_QUERIES)} =====")
        chat(q)

    print("===== 流式接口测试 =====")
    for i, q in enumerate(DEFAULT_STREAM_QUERIES, 1):
        print(f"===== 测试 #{i}/{len(DEFAULT_STREAM_QUERIES)} =====")
        chat_stream(q)


if __name__ == "__main__":
    main()
