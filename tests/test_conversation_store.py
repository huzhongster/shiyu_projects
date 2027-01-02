# -*- coding: utf-8 -*-
"""tests/test_conversation_store.py —— AI智能问答会话归档的回归钉子。

三层一起钉：

1. ``dao.archive_dao`` 的 SQL 行为（去重窗口、计数累加、软删过滤、导出文本）
2. ``services.conversation`` 的业务整形（标题截断、驼峰字段、导出文件名）
3. ``/api/v1/conversations*`` 的 HTTP 契约（列表包络、404、批量删、下载头）

**自清理**：所有 fixture 造的会话 thread_id 统一带 ``pytest-conv-`` 前缀，
用例结束按前缀物理删除，重复跑不会污染演示库（也不会让左栏长出一堆垃圾会话）。
"""
from __future__ import annotations

import json
import urllib.parse

import pytest

from conftest import assert_envelope

pytestmark = pytest.mark.slow

PREFIX = "pytest-conv-"


# ============================================================
# 夹具
# ============================================================
@pytest.fixture(scope="module")
def archive():
    """归档库（``jac_agent``）；不可达就 skip 而不是 fail。"""
    from dao import base  # noqa: PLC0415

    try:
        base.scalar("SELECT 1")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"归档库不可达：{type(e).__name__}: {e}")
    yield base
    # 自清理：先删消息再删会话（顺序无关，但保持与 DAO 一致）
    try:
        base.execute("DELETE FROM jac_message WHERE thread_id LIKE %s", (PREFIX + "%",))
        base.execute("DELETE FROM jac_conversation WHERE thread_id LIKE %s", (PREFIX + "%",))
    except Exception:  # noqa: BLE001 - 清理失败不该让整套变红
        pass


@pytest.fixture()
def tid(archive, request):
    """按用例名生成唯一 thread_id，保证同一用例重复跑也不串数据。"""
    name = request.node.name.replace("_", "-")[:40]
    return f"{PREFIX}{name}"


# ============================================================
# DAO / service
# ============================================================
def test_record_turn_shapes(tid) -> None:
    """一轮问答 → 一条会话头 + 两条消息，计数字段与驼峰命名都要对。"""
    from services import conversation as cs  # noqa: PLC0415

    assert cs.record_turn(
        tid, "面漆色差的根因是什么？", "根因是色漆施工黏度偏高。",
        engine="agent", tool_calls=["mes_sql", "spc_query"],
        subagents={"spc_analyst": "CPK 1.12 偏低"},
    )

    data = cs.get_conversation(tid)
    assert data is not None
    conv = data["conversation"]
    assert conv["threadId"] == tid
    assert conv["title"].startswith("面漆色差")        # 标题默认取首问
    assert conv["messageCount"] == 2 and conv["turnCount"] == 1
    assert conv["deleted"] is False

    roles = [m["role"] for m in data["messages"]]
    assert roles == ["user", "assistant"]
    assistant = data["messages"][1]
    assert assistant["toolCalls"] == ["mes_sql", "spc_query"]
    assert assistant["subagents"] == {"spc_analyst": "CPK 1.12 偏低"}
    # 时间格式统一 'YYYY-MM-DD HH:mm:ss'（前端 slice(5,16)）
    assert len(conv["createdAt"]) == 19 and conv["createdAt"][4] == "-"


def test_title_truncated_and_fallback(tid) -> None:
    """超长首问截断到 60 字（DAO 上限 120），空问题给占位标题。"""
    from services import conversation as cs  # noqa: PLC0415

    cs.record_user(tid, "问" * 200)
    conv = cs.get_conversation(tid)["conversation"]
    assert len(conv["title"]) <= 61, conv["title"]        # 60 字 + 省略号
    assert cs.title_for("") == "(未命名会话)"
    assert cs.title_for("  多   空格\t问题 ") == "多 空格 问题"


def test_dedup_window(tid) -> None:
    """同 role + 同内容在 120s 内重复写入只留一条（重试 / 双通道竞争）。"""
    from dao import archive_dao as ad  # noqa: PLC0415

    first = ad.append_message(tid, "user", "重复问题", dedup=False)
    again = ad.append_message(tid, "user", "重复问题")
    assert again == first, f"重复写入应返回已有 id：{first} vs {again}"
    assert len(ad.list_messages(tid)) == 1


def test_rename_and_soft_delete(tid) -> None:
    """改名可检索；软删后列表不见但库里还在（审计需要）。"""
    from services import conversation as cs  # noqa: PLC0415

    cs.record_turn(tid, "软删测试问题", "软删测试回答。")
    assert cs.rename(tid, "手工改过的标题")
    assert not cs.rename(tid, "   "), "空标题不应算成功"

    hit = cs.list_conversations(keyword="手工改过")
    assert any(x["threadId"] == tid for x in hit["items"])

    result = cs.delete(tid, hard=False)
    assert result["conversations"] == 1
    listed = cs.list_conversations(keyword="手工改过")
    assert all(x["threadId"] != tid for x in listed["items"]), "软删的会话不该出现在列表"
    # 消息仍在（软删只影响列表展示）
    assert cs.get_conversation(tid)["conversation"]["deleted"] is True


def test_hard_delete_cascades(tid, archive) -> None:
    """物理删除必须把 jac_message 一起清掉，不留孤儿行。"""
    from services import conversation as cs  # noqa: PLC0415

    cs.record_turn(tid, "物理删除测试", "物理删除回答。")
    assert cs.get_conversation(tid)["messages"]
    result = cs.delete(tid, hard=True)
    assert result == {"conversations": 1, "messages": 2}, result
    assert cs.get_conversation(tid) is None
    assert archive.scalar("SELECT COUNT(*) FROM jac_message WHERE thread_id = %s", (tid,)) == 0


def test_soft_delete_then_reuse_revives_same_row(tid, archive) -> None:
    """软删后复用同一 thread_id：复活原行、保留旧消息、不产生第二条会话头。"""
    from services import conversation as cs  # noqa: PLC0415

    assert cs.record_turn(tid, "第一次问题", "第一次回答。")
    assert cs.delete(tid, hard=False)["conversations"] == 1

    # 软删后同 thread_id 再写一轮
    assert cs.record_turn(tid, "第二次问题", "第二次回答。")

    data = cs.get_conversation(tid)
    assert data is not None
    conv = data["conversation"]
    assert conv["threadId"] == tid
    assert conv["deleted"] is False
    assert conv["title"].startswith("第一次问题"), "复活应保留原标题"
    assert conv["messageCount"] == 4 and conv["turnCount"] == 2
    contents = [m["content"] for m in data["messages"]]
    assert contents == ["第一次问题", "第一次回答。", "第二次问题", "第二次回答。"]

    rows = archive.scalar(
        "SELECT COUNT(*) FROM jac_conversation WHERE thread_id = %s", (tid,)
    )
    active = archive.scalar(
        "SELECT COUNT(*) FROM jac_conversation WHERE thread_id = %s AND is_deleted = 0",
        (tid,),
    )
    assert rows == 1 and active == 1
    listed = cs.list_conversations(keyword=tid)
    assert any(x["threadId"] == tid for x in listed["items"])

    # 再次软删再硬删：所有历史行与消息一起清空
    assert cs.delete(tid, hard=False)["conversations"] == 1
    assert cs.delete(tid, hard=True) == {"conversations": 1, "messages": 4}
    assert cs.get_conversation(tid) is None


def test_export_markdown_and_json(tid) -> None:
    """Markdown 带标题/元信息/角色小标题/工具调用；JSON 可被 json.loads 还原。"""
    from services import conversation as cs  # noqa: PLC0415

    cs.record_turn(
        tid, "导出测试问题", "导出测试回答。",
        engine="agent", tool_calls=["mes_sql"], subagents={"rca": "轴承磨损"},
    )
    md = cs.export(tid, fmt="md")
    assert md["contentType"].startswith("text/markdown")
    assert md["filename"].endswith(".md")
    body = md["content"]
    for expect in ("# ", "会话 ID", "## 用户", "## AI 助手", "mes_sql", "导出测试回答"):
        assert expect in body, f"Markdown 少了 {expect}：{body[:200]}"

    js = cs.export(tid, fmt="json")
    assert js["filename"].endswith(".json")
    payload = json.loads(js["content"])
    assert payload["conversation"]["threadId"] == tid
    assert len(payload["messages"]) == 2


def test_batch_delete_mixed(tid) -> None:
    """批量删：存在 + 不存在混着传，返回实际删除数而不是报错。"""
    from services import conversation as cs  # noqa: PLC0415

    cs.record_turn(tid, "批量删除测试", "回答。")
    result = cs.batch_delete([tid, PREFIX + "not-exists"], hard=True)
    assert result["requested"] == 2
    assert result["conversations"] == 1


# ============================================================
# HTTP 契约
# ============================================================
def test_http_flow(live) -> None:
    """列表 → 详情 → 改名 → 导出（带下载头）→ 删除 → 404。"""
    from services import conversation as cs  # noqa: PLC0415

    thread = PREFIX + "http-flow"
    try:
        assert cs.record_turn(
            thread, "HTTP 流程问题", "HTTP 流程回答。", tool_calls=["mes_sql"],
        )

        status, payload = live.get(
            "/api/v1/conversations?keyword=" + urllib.parse.quote("HTTP 流程")
        )
        assert status == 200, payload
        assert_envelope(payload, ok=True)
        rows = payload["data"]
        assert any(x["threadId"] == thread for x in rows), rows
        assert payload["meta"]["total"] >= 1

        status, payload = live.get(f"/api/v1/conversations/{thread}")
        assert status == 200, payload
        assert_envelope(payload, ok=True)
        assert payload["data"]["conversation"]["threadId"] == thread
        assert len(payload["data"]["messages"]) == 2

        status, payload = live.patch(f"/api/v1/conversations/{thread}", {"title": "HTTP 改名"})
        assert status == 200, payload
        assert payload["data"]["title"] == "HTTP 改名"

        status, payload = live.get(f"/api/v1/conversations/{thread}/export?fmt=md")
        assert status == 200, payload
        assert "会话 ID" in str(payload)

        status, payload = live.delete(f"/api/v1/conversations/{thread}?hard=1")
        assert status == 200, payload
        assert payload["data"]["conversations"] == 1

        status, payload = live.get(f"/api/v1/conversations/{thread}")
        assert status == 404, payload
        assert_envelope(payload, ok=False)
        assert payload["code"] == 40401
    finally:
        cs.delete(thread, hard=True)


def test_http_rename_requires_title(live) -> None:
    """空标题是 400（参数问题），不要伪装成 404。"""
    from services import conversation as cs  # noqa: PLC0415

    thread = PREFIX + "http-empty-title"
    try:
        cs.record_turn(thread, "改名参数校验", "回答。")
        status, payload = live.patch(f"/api/v1/conversations/{thread}", {"title": "  "})
        assert status == 400, payload
        assert_envelope(payload, ok=False)
    finally:
        cs.delete(thread, hard=True)


def test_http_export_headers(live) -> None:
    """导出响应必须是附件 + RFC5987 中文文件名（跨域读不到就等于没给）。"""
    import urllib.request  # noqa: PLC0415

    from conftest import BASE_URL  # noqa: PLC0415
    from services import conversation as cs  # noqa: PLC0415

    thread = PREFIX + "http-export"
    try:
        cs.record_turn(thread, "导出头测试", "回答。")
        cs.rename(thread, "中文标题-导出")

        req = urllib.request.Request(
            f"{BASE_URL}/api/v1/conversations/{thread}/export?fmt=md&download=1",
            headers=live._headers(),
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            disposition = resp.headers.get("Content-Disposition") or ""
            ctype = resp.headers.get("Content-Type") or ""
            body = resp.read().decode("utf-8")
        assert disposition.startswith("attachment;"), disposition
        assert "filename*=UTF-8''" in disposition, disposition
        assert "%E4%B8%AD%E6%96%87" in disposition, "中文文件名应做 percent-encoding"
        assert ctype.startswith("text/markdown"), ctype
        assert "中文标题-导出" in body
    finally:
        cs.delete(thread, hard=True)
