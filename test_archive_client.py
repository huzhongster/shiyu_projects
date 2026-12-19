#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
对话历史归档 API — 测试客户端
==============================

功能覆盖：
  1. GET  /conversations           — 会话列表（分页 + 搜索）
  2. GET  /conversations/{tid}     — 会话详情
  3. GET  /conversations/{tid}/export — 导出 JSON / Markdown
  4. DELETE /conversations/{tid}   — 删除会话
  5. POST /chat                    — 模拟对话（自动归档验证）

用法：
    python test_archive_client.py                  # 使用默认地址
    python test_archive_client.py --host 10.0.0.1  # 指定服务器地址
    python test_archive_client.py --port 8080       # 指定端口

依赖（标准库即可，无额外依赖）：
    pip install requests    # 可选；若未安装则回退到 urllib
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from datetime import datetime
from typing import Any
from urllib.error import URLError
from urllib.parse import urlencode, quote
from urllib.request import Request, urlopen

# ── 尝试导入 requests（可选，更友好） ──
try:
    import requests as _requests

    _HAS_REQUESTS = True
except ImportError:
    _HAS_REQUESTS = False

# ============================================================
# 配置
# ============================================================

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000


def _base_url(host: str, port: int) -> str:
    return f"http://{host}:{port}"


# ============================================================
# HTTP 工具函数
# ============================================================

def _make_request(
    method: str,
    url: str,
    body: dict | None = None,
    headers: dict | None = None,
    timeout: int = 30,
) -> tuple[int, Any]:
    """发送 HTTP 请求，返回 (status_code, parsed_body)。"""
    if _HAS_REQUESTS:
        merged_headers = {"Content-Type": "application/json"}
        if headers:
            merged_headers.update(headers)
        try:
            if method == "GET":
                resp = _requests.get(url, headers=merged_headers, timeout=timeout)
            elif method == "DELETE":
                resp = _requests.delete(url, headers=merged_headers, timeout=timeout)
            elif method == "POST":
                resp = _requests.post(url, json=body, headers=merged_headers, timeout=timeout)
            else:
                raise ValueError(f"Unsupported method: {method}")

            content_type = resp.headers.get("Content-Type", "")
            if "application/json" in content_type:
                return resp.status_code, resp.json()
            return resp.status_code, resp.text
        except _requests.exceptions.ConnectionError as e:
            return 0, {"error": f"连接失败: {e}"}
        except Exception as e:
            return 0, {"error": str(e)}
    else:
        # urllib fallback
        data_bytes = None
        if body is not None:
            data_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")

        req = Request(url, data=data_bytes, method=method)
        req.add_header("Content-Type", "application/json")
        if headers:
            for k, v in headers.items():
                req.add_header(k, v)

        try:
            with urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
                try:
                    return resp.status, json.loads(raw)
                except json.JSONDecodeError:
                    return resp.status, raw
        except URLError as e:
            return 0, {"error": f"连接失败: {e.reason}"}
        except Exception as e:
            return 0, {"error": str(e)}


# ============================================================
# 输出美化
# ============================================================

class Colors:
    """终端颜色（ANSI）"""
    GREEN = "\033[92m"
    RED = "\033[91m"
    YELLOW = "\033[93m"
    CYAN = "\033[96m"
    BOLD = "\033[1m"
    RESET = "\033[0m"


def _ok(msg: str) -> str:
    return f"{Colors.GREEN}✓{Colors.RESET} {msg}"


def _fail(msg: str) -> str:
    return f"{Colors.RED}✗{Colors.RESET} {msg}"


def _info(msg: str) -> str:
    return f"{Colors.CYAN}ℹ{Colors.RESET} {msg}"


def _section(title: str):
    print(f"\n{'=' * 60}")
    print(f"  {Colors.BOLD}{title}{Colors.RESET}")
    print(f"{'=' * 60}")


def _print_json(obj: Any, max_len: int = 500):
    text = json.dumps(obj, ensure_ascii=False, indent=2)
    if len(text) > max_len:
        print(text[:max_len] + f"\n... (截断，共 {len(text)} 字符)")
    else:
        print(text)


# ============================================================
# 测试用例
# ============================================================

class ArchiveTestClient:
    """对话归档 API 测试客户端"""

    def __init__(self, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT):
        self.base_url = _base_url(host, port)
        self.passed = 0
        self.failed = 0
        self._test_conversation_id: str | None = None  # 测试用的会话 ID

    def _assert(self, condition: bool, test_name: str, detail: str = "") -> bool:
        if condition:
            print(f"  {_ok(test_name)}" + (f" — {detail}" if detail else ""))
            self.passed += 1
            return True
        else:
            print(f"  {_fail(test_name)}" + (f" — {detail}" if detail else ""))
            self.failed += 1
            return False

    # ─────────────────────────────────────
    # 辅助方法：先通过 /chat 创建测试数据
    # ─────────────────────────────────────

    def _create_test_conversation(self) -> str | None:
        """模拟一次 /chat 请求，自动归档对话，返回 thread_id。"""
        _section("0. 准备测试数据 — 发送 /chat 请求")
        tid = str(uuid.uuid4())
        body = {
            "query": f"测试对话：今天是{datetime.now().strftime('%Y-%m-%d')}，请简单回复",
            "history": [],
            "thread_id": tid,
        }

        print(f"  {_info('发送 /chat 请求')} thread_id={tid}")
        status, resp = _make_request("POST", f"{self.base_url}/chat", body=body)

        if status == 200 and resp.get("thread_id"):
            self._test_conversation_id = resp["thread_id"]
            answer_preview = (resp.get("answer", "") or "")[:80]
            print(f"  {_ok('对话完成')} thread_id={tid}, answer={answer_preview}...")
            return tid
        else:
            print(f"  {_fail('对话失败')} status={status}, response={json.dumps(resp, ensure_ascii=False)[:200]}")
            return None

    # ─────────────────────────────────────
    # 测试 1：会话列表
    # ─────────────────────────────────────

    def test_list_conversations(self):
        _section("1. GET /conversations — 会话列表")

        # 1a: 默认分页
        print("\n  [1a] 默认分页（page=1, page_size=20）")
        status, resp = _make_request("GET", f"{self.base_url}/conversations")
        self._assert(status == 200, "状态码 200")
        self._assert(resp.get("success") is True, "success=True")
        self._assert("data" in resp, "包含 data 字段")
        self._assert(isinstance(resp.get("data"), list), "data 是列表")
        self._assert("total" in resp, "包含 total 字段")
        self._assert(resp.get("page") == 1, "page=1")
        print(f"      返回 {resp.get('total', 0)} 个会话，当前页 {len(resp.get('data', []))} 条")
        if resp.get("data"):
            sample = resp["data"][0]
            print(f"      样例: conversation_id={sample.get('conversation_id')}, "
                  f"messages={sample.get('message_count')}, "
                  f"query={sample.get('first_user_query', '')[:50]}")

        # 1b: 指定分页参数
        print("\n  [1b] 指定 page_size=2")
        status, resp = _make_request("GET", f"{self.base_url}/conversations?page_size=2")
        self._assert(status == 200, "状态码 200")
        self._assert(len(resp.get("data", [])) <= 2, f"每页 ≤2 条（实际 {len(resp.get('data', []))} 条）")

        # 1c: 关键词搜索
        print("\n  [1c] 关键词搜索 keyword=测试")
        status, resp = _make_request("GET", f"{self.base_url}/conversations?keyword={quote('测试')}")
        self._assert(status == 200, "状态码 200")
        print(f"      搜索 '测试' 命中 {resp.get('total', 0)} 个会话")

    # ─────────────────────────────────────
    # 测试 2：会话详情
    # ─────────────────────────────────────

    def test_get_conversation_detail(self):
        _section("2. GET /conversations/{thread_id} — 会话详情")

        if not self._test_conversation_id:
            print(f"  {_fail('跳过')} — 没有可用的测试会话 ID")
            return

        tid = self._test_conversation_id

        # 2a: 正常查询
        print(f"\n  [2a] 查询会话详情 thread_id={tid}")
        status, resp = _make_request("GET", f"{self.base_url}/conversations/{tid}")
        self._assert(status == 200, "状态码 200")
        self._assert(resp.get("success") is True, "success=True")
        self._assert(isinstance(resp.get("data"), list), "data 是列表")
        print(f"      共 {resp.get('total', 0)} 条消息")
        for msg in resp.get("data", []):
            print(f"      - [{msg.get('role')}] {msg.get('content', '')[:60]}...  ({msg.get('created_at')})")

        # 2b: 不存在的会话
        print(f"\n  [2b] 查询不存在的会话")
        fake_id = str(uuid.uuid4())
        status, resp = _make_request("GET", f"{self.base_url}/conversations/{fake_id}")
        self._assert(status == 404, f"状态码 404（实际 {status}）")

    # ─────────────────────────────────────
    # 测试 3：导出会话
    # ─────────────────────────────────────

    def test_export_conversation(self):
        _section("3. GET /conversations/{thread_id}/export — 导出会话")

        if not self._test_conversation_id:
            print(f"  {_fail('跳过')} — 没有可用的测试会话 ID")
            return

        tid = self._test_conversation_id

        # 3a: 导出 JSON
        print(f"\n  [3a] 导出 JSON format=json")
        status, resp = _make_request(
            "GET", f"{self.base_url}/conversations/{tid}/export?format=json"
        )
        self._assert(status == 200, f"状态码 200（实际 {status}）")
        if isinstance(resp, str) and resp.startswith("{"):
            parsed = json.loads(resp)
            self._assert(parsed.get("conversation_id") == tid, "conversation_id 匹配")
            self._assert("messages" in parsed, "包含 messages")
            print(f"      导出 {len(parsed.get('messages', []))} 条消息")
            # 保存文件
            fpath = f"/tmp/export_test_{tid[:8]}.json"
            with open(fpath, "w", encoding="utf-8") as f:
                f.write(resp)
            print(f"      已保存到 {fpath}")

        # 3b: 导出 Markdown
        print(f"\n  [3b] 导出 Markdown format=markdown")
        status, resp = _make_request(
            "GET", f"{self.base_url}/conversations/{tid}/export?format=markdown"
        )
        self._assert(status == 200, f"状态码 200（实际 {status}）")
        if isinstance(resp, str):
            self._assert(resp.startswith("# 对话记录"), "Markdown 标题正确")
            print(f"      导出 {len(resp)} 字符的 Markdown")
            fpath = f"/tmp/export_test_{tid[:8]}.md"
            with open(fpath, "w", encoding="utf-8") as f:
                f.write(resp)
            print(f"      已保存到 {fpath}")

        # 3c: 非法 format
        print(f"\n  [3c] 非法 format=pdf")
        status, resp = _make_request(
            "GET", f"{self.base_url}/conversations/{tid}/export?format=pdf"
        )
        self._assert(status == 400, f"状态码 400（实际 {status}）")

        # 3d: 不存在的会话导出
        print(f"\n  [3d] 导出不存在的会话")
        fake_id = str(uuid.uuid4())
        status, _ = _make_request(
            "GET", f"{self.base_url}/conversations/{fake_id}/export?format=json"
        )
        self._assert(status == 404, f"状态码 404（实际 {status}）")

    # ─────────────────────────────────────
    # 测试 4：删除会话
    # ─────────────────────────────────────

    def test_delete_conversation(self):
        _section("4. DELETE /conversations/{thread_id} — 删除会话")

        # 先创建一条临时记录用于测试删除
        tid = str(uuid.uuid4())
        body = {
            "query": "这条消息将被删除（测试用）",
            "history": [],
            "thread_id": tid,
        }
        _make_request("POST", f"{self.base_url}/chat", body=body)
        time.sleep(0.5)  # 等归档写入

        # 4a: 正常删除
        print(f"\n  [4a] 删除会话 thread_id={tid}")
        status, resp = _make_request("DELETE", f"{self.base_url}/conversations/{tid}")
        self._assert(status == 200, f"状态码 200（实际 {status}）")
        self._assert(resp.get("success") is True, "success=True")
        self._assert(resp.get("deleted", 0) > 0, f"deleted > 0（实际 {resp.get('deleted')}）")

        # 4b: 验证已删除
        print(f"\n  [4b] 验证已删除 — 再次查询应返回 404")
        status, _ = _make_request("GET", f"{self.base_url}/conversations/{tid}")
        self._assert(status == 404, f"状态码 404（实际 {status}）")

        # 4c: 重复删除（幂等性）
        print(f"\n  [4c] 重复删除（已删除的会话）")
        status, resp = _make_request("DELETE", f"{self.base_url}/conversations/{tid}")
        self._assert(status == 200, f"状态码 200（实际 {status}）")
        self._assert(resp.get("deleted", 1) == 0, f"deleted=0（实际 {resp.get('deleted')}）")

    # ─────────────────────────────────────
    # 测试 5：多轮对话归档验证
    # ─────────────────────────────────────

    def test_multi_turn_archive(self):
        _section("5. 多轮对话归档验证")

        tid = str(uuid.uuid4())
        queries = [
            "最近一周内，哪个报警代码出现的次数最多？",
            "统计每天分别是多少次",
            "把结果导出为表格",
        ]

        for i, q in enumerate(queries):
            body = {"query": q, "history": [], "thread_id": tid}
            status, resp = _make_request("POST", f"{self.base_url}/chat", body=body)
            print(f"\n  [5.{i + 1}] 第 {i + 1} 轮: {q[:40]}...")
            self._assert(status == 200, f"状态码 200")
            time.sleep(0.5)  # 让归档写入完成

        # 验证归档：应有 6 条消息（3 用户 + 3 AI）
        print(f"\n  [5.4] 验证归档完整性")
        status, resp = _make_request("GET", f"{self.base_url}/conversations/{tid}")
        self._assert(status == 200, "状态码 200")
        total = resp.get("total", 0)
        self._assert(total == 6, f"共 6 条消息（实际 {total}）")

        roles = [m["role"] for m in resp.get("data", [])]
        expected_roles = ["user", "assistant", "user", "assistant", "user", "assistant"]
        self._assert(roles == expected_roles, f"角色顺序正确: {roles}")

        # 清理
        _make_request("DELETE", f"{self.base_url}/conversations/{tid}")

    # ─────────────────────────────────────
    # 测试 6：错误处理
    # ─────────────────────────────────────

    def test_error_handling(self):
        _section("6. 错误处理测试")

        # 6a: 无效的分页参数
        print(f"\n  [6a] page=-1（无效参数）")
        status, resp = _make_request("GET", f"{self.base_url}/conversations?page=-1")
        print(f"      status={status}, detail={resp.get('detail', resp)[:100]}")
        # 不严格 assert，取决于框架如何处理

        # 6b: 空关键词搜索
        print(f"\n  [6b] keyword 为空字符串")
        status, resp = _make_request("GET", f"{self.base_url}/conversations?keyword=")
        self._assert(status == 200, "状态码 200（空关键词等同于不带关键词）")

    # ─────────────────────────────────────
    # 运行全部
    # ─────────────────────────────────────

    def run_all(self):
        print(f"\n{'#' * 60}")
        print(f"#  对话历史归档 API 测试客户端")
        print(f"#  服务地址: {self.base_url}")
        print(f"#  时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        print(f"{'#' * 60}")

        # 先检查服务是否可达
        print(f"\n{Colors.CYAN}正在检查服务连通性...{Colors.RESET}")
        status, resp = _make_request("GET", f"{self.base_url}/health")
        if status != 200:
            print(_fail(f"无法连接到服务 {self.base_url}"))
            print("  请先启动 server.py:  python server.py")
            return

        print(_ok(f"服务可达 — {resp}"))

        # 准备测试数据
        self._create_test_conversation()

        # 运行各测试
        self.test_list_conversations()
        self.test_get_conversation_detail()
        self.test_export_conversation()
        self.test_delete_conversation()
        self.test_multi_turn_archive()
        self.test_error_handling()

        # 汇总
        total = self.passed + self.failed
        print(f"\n{'=' * 60}")
        print(f"  测试完成: {Colors.GREEN}通过 {self.passed}{Colors.RESET} / "
              f"{Colors.RED}失败 {self.failed}{Colors.RESET} / 总计 {total}")
        print(f"{'=' * 60}\n")

        return self.failed == 0


# ============================================================
# 入口
# ============================================================

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="对话历史归档 API 测试客户端",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
    python test_archive_client.py
    python test_archive_client.py --host 10.0.0.1 --port 8080
        """,
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help=f"服务器地址（默认 {DEFAULT_HOST}）")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"端口（默认 {DEFAULT_PORT}）")
    args = parser.parse_args()

    client = ArchiveTestClient(host=args.host, port=args.port)
    success = client.run_all()
    sys.exit(0 if success else 1)
