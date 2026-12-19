# -*- coding: utf-8 -*-
"""
报告/产物下载与结构化产物清单测试
================================
验证产物字段统一到 artifacts 后的契约：

  1. _parse_tool_output 条件触发
     - 工具输出含 pdf 键 → 解析出 pdf 键
     - 工具输出仅含 result 键 → 不含 md/pdf 键
  2. _is_safe_download_name 过滤占位模板名
  3. db_archive.get_conversation_messages 顶层 artifacts 提取
     - metadata_json 含 artifacts → 顶层正确提取（含 kind）
     - 普通消息（无 artifacts）→ 顶层为 None，不抛错
     - report_links 字段已彻底移除
  4. ChatResponse 模型：artifacts 为空时序列化为 null；report_links 字段已移除
  5. _extract_report_file_paths 纯文本路径提取
  6. /download 端点：多根白名单 + 子路径 + basename 兼容 + 防穿越
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# 注意：server.py 导入较重（deepagents/langchain），且其模块级 DB 初始化
# 会向 pymysql.connect 传 host 等 kwargs，而 conftest 的全局 mock 不接受
# kwargs → 在导入期间换一个接受任意参数的 mock，并用 fixture 惰性导入。
# 各 init 函数均有"数据库未就绪静默失败"保护，导入是安全的。
from db_archive import get_conversation_messages as archive_get_messages  # noqa: E402


def _make_conn_any(*args, **kwargs):
    conn = MagicMock(name="pymysql.Connection")
    cur = MagicMock(name="pymysql.Cursor")
    ctx = MagicMock(name="cursor.ctx")
    ctx.__enter__.return_value = cur
    ctx.__exit__.return_value = False
    conn.cursor.return_value = ctx
    cur.fetchone.return_value = None
    cur.fetchall.return_value = []
    return conn


@pytest.fixture(scope="module")
def server_mod():
    """导入 server 模块一次（重），整个测试模块复用。"""
    import pymysql

    with patch.object(pymysql, "connect", side_effect=_make_conn_any):
        import server  # noqa: F401

    return server


# ═══════════════════════════════════════════════════════════════
# 1. _parse_tool_output 条件触发
# ═══════════════════════════════════════════════════════════════

class TestParseToolOutputConditional:
    def test_pdf_key_present(self, server_mod):
        out = '{"result": true, "md": "/deepagent_plc/data/r.md", "pdf": "/deepagent_plc/data/r.pdf"}'
        parsed = server_mod._parse_tool_output(out)
        assert isinstance(parsed, dict)
        assert parsed.get("pdf", "").endswith(".pdf")

    def test_plain_result_no_report_keys(self, server_mod):
        out = '{"result": true, "value": 42}'
        parsed = server_mod._parse_tool_output(out)
        assert isinstance(parsed, dict)
        assert "md" not in parsed
        assert "pdf" not in parsed

    def test_non_json_string_returns_none(self, server_mod):
        assert server_mod._parse_tool_output("设备查询完成，共 3 条记录") is None


# ═══════════════════════════════════════════════════════════════
# 2. _is_safe_download_name
# ═══════════════════════════════════════════════════════════════

class TestIsSafeDownloadName:
    def test_valid_names(self, server_mod):
        assert server_mod._is_safe_download_name("capacity_analysis_report_20260817.pdf")
        assert server_mod._is_safe_download_name("报告_20260817.md")

    def test_placeholder_template_names_rejected(self, server_mod):
        assert not server_mod._is_safe_download_name("aps_plan_...pdf")
        assert not server_mod._is_safe_download_name("report_{date}.pdf")
        assert not server_mod._is_safe_download_name("")

    def test_bad_extension_rejected(self, server_mod):
        assert not server_mod._is_safe_download_name("report.docx")


# ═══════════════════════════════════════════════════════════════
# 3. archive_get_messages 顶层 artifacts 提取（report_links 已移除）
# ═══════════════════════════════════════════════════════════════

class TestArchiveTopLevelArtifacts:
    """mock pymysql cursor 返回不同 metadata_json，验证顶层提取逻辑。

    注意：直接打桩 db_archive._get_conn，避免依赖全局 MockConnect 的返回值
    （repo memory: 路由级测试应 monkeypatch 具体函数而非全局 DB mock）。
    """

    @staticmethod
    def _rows(metadata_json):
        return [
            {
                "id": 1,
                "conversation_id": "c1",
                "message_id": "m1",
                "role": "assistant",
                "content": "回答",
                "metadata_json": metadata_json,
                "created_at": None,
                "user_id": 1,
            }
        ]

    def _run(self, monkeypatch, metadata_json):
        conn = MagicMock()
        cur = MagicMock()
        ctx = MagicMock()
        ctx.__enter__.return_value = cur
        ctx.__exit__.return_value = False
        conn.cursor.return_value = ctx
        cur.fetchone.return_value = {"total": 1}
        cur.fetchall.return_value = self._rows(metadata_json)
        monkeypatch.setattr("db_archive._get_conn", lambda: conn)
        return archive_get_messages(conversation_id="c1", page=1, page_size=100)

    def test_artifacts_extracted_to_top_level(self, monkeypatch):
        meta = json.dumps(
            {"type": "chat", "artifacts": [{"name": "r.pdf", "kind": "report"}]},
            ensure_ascii=False,
        )
        result = self._run(monkeypatch, meta)
        assert result["success"] is True
        row = result["data"][0]
        assert row["artifacts"][0]["name"] == "r.pdf"
        assert row["artifacts"][0]["kind"] == "report"
        # report_links 字段已彻底移除，历史详情不再返回
        assert "report_links" not in row
        # metadata_json 原样保留，向后兼容
        assert isinstance(row["metadata_json"], dict)

    def test_plain_message_top_level_is_none(self, monkeypatch):
        meta = json.dumps({"type": "chat", "elapsed_ms": 100}, ensure_ascii=False)
        result = self._run(monkeypatch, meta)
        assert result["success"] is True
        assert result["data"][0]["artifacts"] is None
        assert "report_links" not in result["data"][0]

    def test_null_metadata_json_top_level_is_none(self, monkeypatch):
        result = self._run(monkeypatch, None)
        assert result["success"] is True
        assert result["data"][0]["artifacts"] is None
        assert "report_links" not in result["data"][0]


# ═══════════════════════════════════════════════════════════════
# 4. ChatResponse：空 artifacts 序列化为 null；report_links 已移除
# ═══════════════════════════════════════════════════════════════

class TestChatResponseSerialization:
    def test_empty_artifacts_serializes_to_null(self, server_mod):
        resp = server_mod.ChatResponse(answer="普通问答", artifacts=None)
        payload = resp.model_dump()
        assert payload["artifacts"] is None
        # 序列化后前端拿到的就是 null 而非 {}
        assert json.loads(resp.model_dump_json())["artifacts"] is None

    def test_present_artifacts_serializes_normally(self, server_mod):
        artifacts = [{"name": "r.pdf", "ext": "pdf", "kind": "report"}]
        resp = server_mod.ChatResponse(answer="报告完成", artifacts=artifacts)
        assert resp.model_dump()["artifacts"] == artifacts

    def test_report_links_field_removed(self, server_mod):
        # report_links 已从响应模型中移除
        assert "report_links" not in server_mod.ChatResponse.model_fields


# ═══════════════════════════════════════════════════════════════
# 5. _extract_report_file_paths 纯文本路径提取（白名单根 + 真实存在）
# ═══════════════════════════════════════════════════════════════

class TestExtractReportFilePaths:
    """用真实临时文件验证：只收录白名单根内、实际存在的 .md/.pdf。"""

    @pytest.fixture
    def roots(self, tmp_path, monkeypatch, server_mod):
        """把 PROJECT_ROOT 与 DOWNLOAD_ROOTS 都指向 tmp_path，隔离真实项目目录。"""
        data_dir = tmp_path / "data"
        log_dir = tmp_path / "log" / "output"
        data_dir.mkdir(parents=True)
        log_dir.mkdir(parents=True)
        (log_dir / "st10_cpk_analysis.md").write_text("# md", encoding="utf-8")
        (log_dir / "st10_cpk_analysis.pdf").write_bytes(b"%PDF-1.4")
        (data_dir / "legacy_report.pdf").write_bytes(b"%PDF-1.4")
        monkeypatch.setattr(server_mod, "PROJECT_ROOT", tmp_path)
        monkeypatch.setattr(
            server_mod,
            "DOWNLOAD_ROOTS",
            [data_dir.resolve(), log_dir.resolve()],
        )
        return data_dir, log_dir

    def test_absolute_physical_path_with_dotdot(self, roots, server_mod, tmp_path):
        """绝对物理路径（含 ..）解析归一后命中 log/output。"""
        text = (
            f"[OUTPUT] saved: {tmp_path}/skills/analysis/scripts/"
            f"../../../log/output/st10_cpk_analysis.md"
        )
        found = server_mod._extract_report_file_paths(text)
        assert found == [(tmp_path / "log" / "output" / "st10_cpk_analysis.md").resolve()]

    def test_absolute_path_with_wrong_dotdot_depth_excluded(self, roots, server_mod, tmp_path):
        """.. 层级错误导致解析到不存在路径时，不应误收录。"""
        text = (
            f"[OUTPUT] saved: {tmp_path}/skills/analysis/scripts/"
            f"../../log/output/st10_cpk_analysis.md"
        )
        assert server_mod._extract_report_file_paths(text) == []

    def test_virtual_path_mapped_to_project_root(self, roots, server_mod, tmp_path):
        text = "结果文件：/log/output/st10_cpk_analysis.pdf"
        found = server_mod._extract_report_file_paths(text)
        assert found == [(tmp_path / "log" / "output" / "st10_cpk_analysis.pdf").resolve()]

    def test_relative_path(self, roots, server_mod, tmp_path):
        text = "报告见 log/output/st10_cpk_analysis.md（Markdown）"
        found = server_mod._extract_report_file_paths(text)
        assert found == [(tmp_path / "log" / "output" / "st10_cpk_analysis.md").resolve()]

    def test_virtual_data_path(self, roots, server_mod, tmp_path):
        found = server_mod._extract_report_file_paths("/data/legacy_report.pdf")
        assert found == [(tmp_path / "data" / "legacy_report.pdf").resolve()]

    def test_nonexistent_file_excluded(self, roots, server_mod):
        assert server_mod._extract_report_file_paths("见 log/output/not_there.pdf") == []

    def test_outside_whitelist_excluded(self, roots, server_mod, tmp_path):
        outside = tmp_path / "elsewhere" / "x.pdf"
        outside.parent.mkdir()
        outside.write_bytes(b"%PDF-1.4")
        assert server_mod._extract_report_file_paths(str(outside)) == []

    def test_hidden_file_excluded(self, roots, server_mod, tmp_path):
        log_dir = roots[1]
        (log_dir / ".hidden.pdf").write_bytes(b"%PDF-1.4")
        assert server_mod._extract_report_file_paths("log/output/.hidden.pdf") == []

    def test_cjk_punctuation_not_swallowed_into_token(self, roots, server_mod, tmp_path):
        """中文括号等标点不应被吞进 token（否则路径失配）。"""
        text = "文件：log/output/st10_cpk_analysis.pdf（PDF，707KB）"
        found = server_mod._extract_report_file_paths(text)
        assert found == [(tmp_path / "log" / "output" / "st10_cpk_analysis.pdf").resolve()]

    def test_url_token_ignored(self, roots, server_mod):
        text = "下载：http://localhost:8000/download?filename=st10_cpk_analysis.pdf"
        assert server_mod._extract_report_file_paths(text) == []

    def test_non_str_input(self, roots, server_mod):
        assert server_mod._extract_report_file_paths(None) == []
        assert server_mod._extract_report_file_paths(["log/output/x.pdf"]) == []


# ═══════════════════════════════════════════════════════════════
# 6. /download 端点：多根白名单 + 子路径 + basename 兼容 + 防穿越
# ═══════════════════════════════════════════════════════════════

class TestDownloadEndpointMultiRoot:
    @pytest.fixture
    def roots(self, tmp_path, monkeypatch, server_mod):
        data_dir = tmp_path / "data"
        log_dir = tmp_path / "log" / "output"
        data_dir.mkdir(parents=True)
        log_dir.mkdir(parents=True)
        (data_dir / "legacy_report.pdf").write_bytes(b"%PDF-1.4 data")
        (log_dir / "st10_cpk_analysis.pdf").write_bytes(b"%PDF-1.4 log")
        (log_dir / "st10_cpk_analysis.md").write_text("# md", encoding="utf-8")
        (log_dir / "notes.txt").write_text("txt", encoding="utf-8")
        (tmp_path / "secret.pdf").write_bytes(b"%PDF-1.4 secret")
        monkeypatch.setattr(server_mod, "PROJECT_ROOT", tmp_path)
        monkeypatch.setattr(
            server_mod,
            "DOWNLOAD_ROOTS",
            [data_dir.resolve(), log_dir.resolve()],
        )
        return data_dir, log_dir

    @staticmethod
    def _call(server_mod, filename: str):
        import asyncio
        return asyncio.run(server_mod.download_report(filename=filename))

    def test_subpath_log_output_pdf(self, roots, server_mod):
        resp = self._call(server_mod, "log/output/st10_cpk_analysis.pdf")
        assert resp.media_type == "application/pdf"
        assert Path(resp.path).name == "st10_cpk_analysis.pdf"

    def test_subpath_data_pdf(self, roots, server_mod):
        resp = self._call(server_mod, "data/legacy_report.pdf")
        assert resp.media_type == "application/pdf"
        assert Path(resp.path).name == "legacy_report.pdf"

    def test_subpath_md_media_type(self, roots, server_mod):
        # 聊天门户产物体系：md 的 MIME 带 charset 后缀
        resp = self._call(server_mod, "log/output/st10_cpk_analysis.md")
        assert resp.media_type.startswith("text/markdown")
        assert "charset=utf-8" in resp.media_type

    def test_subpath_txt_now_allowed(self, roots, server_mod):
        """聊天门户产物体系扩展：txt/log 等文本类型已进入白名单。"""
        resp = self._call(server_mod, "log/output/notes.txt")
        assert resp.media_type.startswith("text/plain")

    def test_basename_backward_compatible(self, roots, server_mod):
        """旧归档链接仅含 basename 时按根顺序递归查找。"""
        resp = self._call(server_mod, "st10_cpk_analysis.pdf")
        assert resp.media_type == "application/pdf"
        assert Path(resp.path).name == "st10_cpk_analysis.pdf"

    def test_basename_priority_data_first(self, roots, server_mod, tmp_path):
        """同名文件同时存在于两个根时，优先 data/（白名单顺序）。"""
        log_dir = roots[1]
        (log_dir / "legacy_report.pdf").write_bytes(b"%PDF-1.4 log copy")
        resp = self._call(server_mod, "legacy_report.pdf")
        assert (tmp_path / "data" / "legacy_report.pdf").resolve() == Path(resp.path).resolve()

    def test_dotdot_traversal_blocked(self, roots, server_mod):
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as ei:
            self._call(server_mod, "../../secret.pdf")
        assert ei.value.status_code == 404

    def test_absolute_path_blocked(self, roots, server_mod, tmp_path):
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as ei:
            self._call(server_mod, str(tmp_path / "secret.pdf"))
        assert ei.value.status_code == 404

    def test_outside_whitelist_subpath_blocked(self, roots, server_mod):
        from fastapi import HTTPException
        # 白名单外（secret.pdf 在项目根，不在 data/ 或 log/output/）
        with pytest.raises(HTTPException) as ei:
            self._call(server_mod, "secret.pdf")
        assert ei.value.status_code == 404

    def test_hidden_file_blocked(self, roots, server_mod, tmp_path):
        from fastapi import HTTPException
        (tmp_path / "data" / ".env").write_text("x", encoding="utf-8")
        with pytest.raises(HTTPException) as ei:
            self._call(server_mod, ".env")
        assert ei.value.status_code == 404

    def test_non_md_pdf_suffix_400(self, roots, server_mod, tmp_path):
        from fastapi import HTTPException
        # txt 已允许；可执行文件仍被拒绝
        (tmp_path / "log" / "output" / "notes.exe").write_bytes(b"MZ")
        with pytest.raises(HTTPException) as ei:
            self._call(server_mod, "log/output/notes.exe")
        assert ei.value.status_code == 400

    def test_nonexistent_404(self, roots, server_mod):
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as ei:
            self._call(server_mod, "log/output/nope.pdf")
        assert ei.value.status_code == 404

    def test_double_encoded_subpath(self, roots, server_mod):
        """浏览器对 % 二次编码：filename=log%252Foutput%252Fx.pdf（框架解码一次后）"""
        resp = self._call(server_mod, "log%252Foutput%252Fst10_cpk_analysis.pdf")
        assert Path(resp.path).name == "st10_cpk_analysis.pdf"

