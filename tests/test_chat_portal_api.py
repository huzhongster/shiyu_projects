# -*- coding: utf-8 -*-
"""
聊天门户 API 测试
================
覆盖 docs/index.html 原型对应的后端能力：

  1. 下载白名单扩展：_is_safe_download_name / _REPORT_TOKEN_RE 新后缀
  2. _resolve_tool_output_path：相对 / 绝对 / 虚拟路径归一
  3. 会话产物隔离：_build_workspace_directive / _build_attachments_directive
  4. _collect_artifacts：会话目录时间窗 + 工具路径 + 去重/过滤/上限
  5. _cleanup_conversation_dirs：会话删除目录清理
  6. /download 端点：inline 预览、后缀白名单、404、可选 token
  7. 上传接口：POST /api/chat/upload（成功/后缀拒绝/大小限制）
  8. 文件管理：GET/DELETE /api/chat/files/{fid}（属主校验/状态机）
  9. resolve_attachments：tmp→会话目录移动 / 幂等 / 跨会话复制
 10. db_archive 顶层提取 artifacts/attachments
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _make_conn_any(*args, **kwargs):
    """接受任意参数的 pymysql mock（server.py 导入窗口用）。"""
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
# 1. 下载白名单扩展
# ═══════════════════════════════════════════════════════════════

class TestDownloadWhitelistExt:
    @pytest.mark.parametrize("name", [
        "chart.png", "photo.jpg", "photo.jpeg", "data.csv", "sheet.xlsx",
        "run.log", "note.txt", "page.html", "conf.json", "report.md", "report.pdf",
    ])
    def test_new_extensions_accepted(self, server_mod, name):
        assert server_mod._is_safe_download_name(name) is True

    @pytest.mark.parametrize("name", [
        "evil.exe", "script.py", "archive.zip", "noext",
    ])
    def test_disallowed_extensions_rejected(self, server_mod, name):
        assert server_mod._is_safe_download_name(name) is False

    def test_extension_case_insensitive(self, server_mod):
        assert server_mod._is_safe_download_name("CHART.PNG") is True

    def test_token_regex_matches_new_exts(self, server_mod):
        text = "已生成 log/output/t1/chart.png 与 data/r.csv 以及 out.xlsx，请查收"
        toks = server_mod._REPORT_TOKEN_RE.findall(text)
        joined = " ".join(toks)
        assert "chart.png" in joined
        assert "r.csv" in joined
        assert "out.xlsx" in joined

    def test_token_regex_ignores_unknown_ext(self, server_mod):
        toks = server_mod._REPORT_TOKEN_RE.findall("输出文件 movie.mp4 music.wav")
        assert toks == []


# ═══════════════════════════════════════════════════════════════
# 2. _resolve_tool_output_path
# ═══════════════════════════════════════════════════════════════

class TestResolveToolOutputPath:
    def test_none_and_garbage(self, server_mod):
        assert server_mod._resolve_tool_output_path(None) is None
        assert server_mod._resolve_tool_output_path("") is None
        assert server_mod._resolve_tool_output_path("{}") is None

    def test_relative_path_resolved_against_project_root(self, server_mod):
        p = server_mod._resolve_tool_output_path("requirements.txt")
        assert p is not None and p.name == "requirements.txt"

    def test_existing_absolute_path(self, server_mod):
        real = (server_mod.PROJECT_ROOT / "requirements.txt").resolve()
        p = server_mod._resolve_tool_output_path(str(real))
        assert p is not None and p == real


# ═══════════════════════════════════════════════════════════════
# 3. 会话产物隔离指令
# ═══════════════════════════════════════════════════════════════

class TestWorkspaceDirectives:
    def test_workspace_directive_contains_session_dir(self, server_mod):
        d = server_mod._build_workspace_directive("conv-xyz")
        assert "log/output/conv-xyz/" in d
        assert "--output_dir" in d
        assert "/tmp" in d  # 明令禁止写入 /tmp

    def test_attachments_directive_dual_paths(self, server_mod):
        metas = [{
            "file_id": "f1", "name": "产线数据.csv", "size": 1024,
            "path": "data/uploads/conv-xyz/产线数据.csv",
            "vpath": "/data/uploads/conv-xyz/产线数据.csv",
        }]
        d = server_mod._build_attachments_directive(metas, "conv-xyz")
        assert "data/uploads/conv-xyz/产线数据.csv" in d
        assert "/data/uploads/conv-xyz/产线数据.csv" in d
        assert "--csv" in d

    def test_resolve_request_attachments_empty(self, server_mod):
        assert server_mod._resolve_request_attachments(None, "t", 1) == []
        assert server_mod._resolve_request_attachments([], "t", 1) == []

    def test_resolve_request_attachments_swallows_errors(self, server_mod, monkeypatch):
        import routes.chat_portal_routes as portal

        def boom(*a, **k):
            raise RuntimeError("db down")

        monkeypatch.setattr(portal, "resolve_attachments", boom)
        assert server_mod._resolve_request_attachments(["f1"], "t", 1) == []


# ═══════════════════════════════════════════════════════════════
# 4. _collect_artifacts
# ═══════════════════════════════════════════════════════════════

class TestCollectArtifacts:
    def test_session_dir_time_window_and_dedup(self, server_mod, tmp_path):
        tid = "pytest-collect-1"
        session_dir = server_mod.PROJECT_ROOT / "log" / "output" / tid
        session_dir.mkdir(parents=True, exist_ok=True)
        try:
            t_start = time.time()
            fresh = session_dir / "chart.png"
            fresh.write_bytes(b"\x89PNG fake")
            stale = session_dir / "old.png"
            stale.write_bytes(b"old")
            # 旧文件：mtime 回拨到 1 小时前
            old_ts = t_start - 3600
            import os
            os.utime(stale, (old_ts, old_ts))

            items = server_mod._collect_artifacts(tid, "http://x:8000", t_start, [fresh])
            names = [i["name"] for i in items]
            assert names == ["chart.png"]  # 新文件保留、旧文件剔除、去重（fresh 重复提供）
            item = items[0]
            assert item["ext"] == "png"
            assert item["kind"] == "image"
            assert item["size"] == len(b"\x89PNG fake")
            assert item["url"].startswith("http://x:8000/download?filename=")
            assert item["inline_url"].endswith("&inline=1")
        finally:
            import shutil as _sh
            _sh.rmtree(session_dir, ignore_errors=True)

    def test_filters_non_whitelisted_and_outside_roots(self, server_mod, tmp_path):
        tid = "pytest-collect-2"
        session_dir = server_mod.PROJECT_ROOT / "log" / "output" / tid
        session_dir.mkdir(parents=True, exist_ok=True)
        try:
            t_start = time.time()
            (session_dir / "a.png").write_bytes(b"png")
            (session_dir / "b.exe").write_bytes(b"exe")  # 后缀不合规
            outside = tmp_path / "c.png"
            outside.write_bytes(b"outside")              # 白名单根之外
            items = server_mod._collect_artifacts(tid, "http://x:8000", t_start, [outside])
            assert [i["name"] for i in items] == ["a.png"]
        finally:
            import shutil as _sh
            _sh.rmtree(session_dir, ignore_errors=True)

    def test_max_items_cap(self, server_mod):
        tid = "pytest-collect-3"
        session_dir = server_mod.PROJECT_ROOT / "log" / "output" / tid
        session_dir.mkdir(parents=True, exist_ok=True)
        try:
            t_start = time.time()
            for i in range(8):
                (session_dir / f"f{i}.txt").write_text(str(i))
            items = server_mod._collect_artifacts(tid, "http://x:8000", t_start, None, max_items=5)
            assert len(items) == 5
        finally:
            import shutil as _sh
            _sh.rmtree(session_dir, ignore_errors=True)


# ═══════════════════════════════════════════════════════════════
# 5. _cleanup_conversation_dirs
# ═══════════════════════════════════════════════════════════════

class TestCleanupConversationDirs:
    def test_removes_both_dirs(self, server_mod):
        tid = "pytest-cleanup-1"
        out_dir = server_mod.PROJECT_ROOT / "log" / "output" / tid
        up_dir = server_mod.PROJECT_ROOT / "data" / "uploads" / tid
        out_dir.mkdir(parents=True, exist_ok=True)
        up_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "a.png").write_bytes(b"a")
        (up_dir / "b.csv").write_text("b")
        server_mod._cleanup_conversation_dirs(tid)
        assert not out_dir.exists()
        assert not up_dir.exists()

    def test_missing_dirs_no_error(self, server_mod):
        server_mod._cleanup_conversation_dirs("pytest-nonexistent-tid")


# ═══════════════════════════════════════════════════════════════
# 6. /download 端点（inline 预览 / 白名单 / 404 / token）
# ═══════════════════════════════════════════════════════════════

class TestDownloadEndpoint:
    @pytest.fixture(scope="class")
    def client(self, server_mod):
        return TestClient(server_mod.app)

    @pytest.fixture()
    def sample_png(self, server_mod):
        """在白名单根 data/ 下建临时产物文件，用后删除。"""
        f = server_mod.PROJECT_ROOT / "data" / "pytest_portal_chart.png"
        f.write_bytes(b"\x89PNG fake data")
        yield f
        f.unlink(missing_ok=True)

    def test_inline_preview_headers(self, client, sample_png):
        from urllib.parse import quote
        resp = client.get(f"/download?filename={quote('data/pytest_portal_chart.png')}&inline=1")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("image/png")
        assert resp.headers["content-disposition"].startswith("inline")

    def test_attachment_by_default(self, client, sample_png):
        from urllib.parse import quote
        resp = client.get(f"/download?filename={quote('data/pytest_portal_chart.png')}")
        assert resp.status_code == 200
        assert not resp.headers["content-disposition"].startswith("inline")

    def test_disallowed_suffix_400(self, client, server_mod):
        f = server_mod.PROJECT_ROOT / "data" / "pytest_portal_bad.exe"
        f.write_bytes(b"MZ")
        try:
            from urllib.parse import quote
            resp = client.get(f"/download?filename={quote('data/pytest_portal_bad.exe')}")
            assert resp.status_code == 400
        finally:
            f.unlink(missing_ok=True)

    def test_missing_file_404(self, client):
        resp = client.get("/download?filename=data/pytest_not_exist_file.png")
        assert resp.status_code == 404


# ═══════════════════════════════════════════════════════════════
# 7~9. 上传 / 文件管理 / 附件随消息发送（chat_portal_routes）
# ═══════════════════════════════════════════════════════════════

@pytest.fixture()
def portal_env(tmp_path, monkeypatch):
    """独立的上传环境：临时 UPLOAD_ROOT + 固定 JWT 用户。"""
    import routes.chat_portal_routes as portal

    upload_root = tmp_path / "uploads"
    # 注意：_PROJECT_ROOT 需与 UPLOAD_ROOT 同源，否则 relative_to 会抛 ValueError
    monkeypatch.setattr(portal, "_PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(portal, "UPLOAD_ROOT", upload_root)
    monkeypatch.setattr(portal, "UPLOAD_TMP_DIR", upload_root / "tmp")
    monkeypatch.setattr(portal, "UPLOAD_INDEX_FILE", upload_root / "index.json")

    import auth.jwt_handler as jwt_mod
    monkeypatch.setattr(
        jwt_mod, "get_user_from_token",
        lambda tok: {"user_id": 1001, "username": "tester"} if tok == "good" else None,
    )

    app = FastAPI()
    app.include_router(portal.router)
    client = TestClient(app)
    return portal, client, upload_root


class TestPortalStatus:
    def test_status_ok(self, portal_env):
        portal, client, _ = portal_env
        portal.STATUS_INFO.update(model="deepseek-chat", skills_count=41)
        resp = client.get("/api/portal/status", headers={"Authorization": "Bearer good"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["user"]["user_id"] == 1001
        assert body["skills_count"] == 41

    def test_status_401_without_token(self, portal_env):
        _, client, _ = portal_env
        assert client.get("/api/portal/status").status_code == 401
        assert client.get(
            "/api/portal/status", headers={"Authorization": "Bearer bad"}
        ).status_code == 401


class TestUpload:
    def test_upload_success_lands_in_tmp(self, portal_env):
        portal, client, upload_root = portal_env
        resp = client.post(
            "/api/chat/upload",
            headers={"Authorization": "Bearer good"},
            files=[("files", ("产线数据.csv", b"a,b\n1,2", "text/csv"))],
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True and len(body["files"]) == 1
        meta = body["files"][0]
        assert meta["name"] == "产线数据.csv"
        assert meta["file_id"].endswith("-1001")
        tmp_file = upload_root / "tmp" / f"{meta['file_id']}_产线数据.csv"
        assert tmp_file.is_file()

    def test_upload_rejects_bad_ext(self, portal_env):
        _, client, _ = portal_env
        resp = client.post(
            "/api/chat/upload",
            headers={"Authorization": "Bearer good"},
            files=[("files", ("视频.mp4", b"xxxx", "video/mp4"))],
        )
        body = resp.json()
        assert body["files"] == []
        assert body["failures"][0]["reason"].startswith("不支持的文件类型")

    def test_upload_size_limit(self, portal_env, monkeypatch):
        portal, client, upload_root = portal_env
        monkeypatch.setattr(portal, "MAX_UPLOAD_SIZE", 10)
        resp = client.post(
            "/api/chat/upload",
            headers={"Authorization": "Bearer good"},
            files=[("files", ("big.csv", b"x" * 64, "text/csv"))],
        )
        body = resp.json()
        assert body["files"] == []
        assert "超过" in body["failures"][0]["reason"]
        assert not list((upload_root / "tmp").glob("big*"))  # 半成品已清理

    def test_upload_401(self, portal_env):
        _, client, _ = portal_env
        resp = client.post(
            "/api/chat/upload",
            files=[("files", ("a.csv", b"1", "text/csv"))],
        )
        assert resp.status_code == 401


class TestFileManage:
    def _upload_one(self, client, name="a.csv"):
        resp = client.post(
            "/api/chat/upload",
            headers={"Authorization": "Bearer good"},
            files=[("files", (name, b"a,b\n1,2", "text/csv"))],
        )
        return resp.json()["files"][0]["file_id"]

    def test_get_and_delete_lifecycle(self, portal_env):
        portal, client, _ = portal_env
        fid = self._upload_one(client)

        info = client.get(f"/api/chat/files/{fid}", headers={"Authorization": "Bearer good"})
        assert info.status_code == 200
        assert info.json()["status"] == "tmp"

        # 未登录 401 / 未知 404
        assert client.get(f"/api/chat/files/{fid}").status_code == 401
        assert client.get("/api/chat/files/unknown-9999",
                          headers={"Authorization": "Bearer good"}).status_code == 404

        # 删除后 404
        resp = client.delete(f"/api/chat/files/{fid}", headers={"Authorization": "Bearer good"})
        assert resp.status_code == 200
        assert client.get(f"/api/chat/files/{fid}",
                          headers={"Authorization": "Bearer good"}).status_code == 404

    def test_delete_after_send_400(self, portal_env):
        portal, client, _ = portal_env
        fid = self._upload_one(client)
        portal.resolve_attachments([fid], "conv-t1", 1001)
        resp = client.delete(f"/api/chat/files/{fid}", headers={"Authorization": "Bearer good"})
        assert resp.status_code == 400

    def test_ownership_forbidden(self, portal_env):
        import auth.jwt_handler as jwt_mod
        portal, client, upload_root = portal_env
        fid = self._upload_one(client)  # 属主 1001

        # 切换为用户 2002
        portal_env_jwt = jwt_mod.get_user_from_token
        jwt_mod.get_user_from_token = lambda tok: {"user_id": 2002, "username": "other"}
        try:
            assert client.get(f"/api/chat/files/{fid}",
                              headers={"Authorization": "Bearer good"}).status_code == 403
            assert client.delete(f"/api/chat/files/{fid}",
                                 headers={"Authorization": "Bearer good"}).status_code == 403
            # resolve 也拒绝跨属主
            resolved, errors = portal.resolve_attachments([fid], "conv-x", 2002)
            assert resolved == [] and errors[0]["reason"] == "无权使用该文件"
        finally:
            jwt_mod.get_user_from_token = portal_env_jwt


class TestResolveAttachments:
    def _upload(self, client, name):
        resp = client.post(
            "/api/chat/upload",
            headers={"Authorization": "Bearer good"},
            files=[("files", (name, b"a,b\n1,2", "text/csv"))],
        )
        return resp.json()["files"][0]["file_id"]

    def test_move_tmp_to_conversation_dir(self, portal_env):
        portal, client, upload_root = portal_env
        fid = self._upload(client, "in.csv")
        resolved, errors = portal.resolve_attachments([fid], "conv-a", 1001)
        assert errors == []
        assert len(resolved) == 1
        item = resolved[0]
        assert item["path"].endswith("conv-a/in.csv")
        assert item["path"].startswith("uploads/")
        # 实际落位校验（UPLOAD_ROOT 为 tmp_path 下）
        assert (upload_root / "conv-a" / "in.csv").is_file()
        assert not (upload_root / "tmp" / f"{fid}_in.csv").exists()
        # vpath 为虚拟路径
        assert item["vpath"] == "/" + item["path"]

    def test_idempotent_resend_same_thread(self, portal_env):
        portal, client, upload_root = portal_env
        fid = self._upload(client, "dup.csv")
        r1, _ = portal.resolve_attachments([fid], "conv-b", 1001)
        r2, _ = portal.resolve_attachments([fid], "conv-b", 1001)
        assert r1[0]["path"] == r2[0]["path"]

    def test_cross_thread_copy(self, portal_env):
        portal, client, upload_root = portal_env
        fid = self._upload(client, "cross.csv")
        portal.resolve_attachments([fid], "conv-c1", 1001)
        r2, _ = portal.resolve_attachments([fid], "conv-c2", 1001)
        assert (upload_root / "conv-c1" / "cross.csv").is_file()  # 原文件保留
        assert (upload_root / "conv-c2" / "cross.csv").is_file()  # 复制到位

    def test_name_collision_prefix(self, portal_env):
        portal, client, upload_root = portal_env
        fid1 = self._upload(client, "same.csv")
        portal.resolve_attachments([fid1], "conv-d", 1001)
        # 会话目录手工放置同名文件后，再上传并发送 → 加前缀避免覆盖
        fid2 = self._upload(client, "same.csv")
        resolved, _ = portal.resolve_attachments([fid2], "conv-d", 1001)
        assert (upload_root / "conv-d" / f"{fid2}-same.csv").is_file()

    def test_unknown_file_id_reported(self, portal_env):
        portal, _, _ = portal_env
        resolved, errors = portal.resolve_attachments(["nope-0"], "conv-e", 1001)
        assert resolved == []
        assert errors[0]["reason"].startswith("文件不存在")


# ═══════════════════════════════════════════════════════════════
# 10. db_archive 顶层提取 artifacts/attachments
# ═══════════════════════════════════════════════════════════════

class TestDbArchiveTopLevelExtraction:
    def _fake_db_archive(self, monkeypatch, rows):
        """给 db_archive.get_conversation_messages 打桩：绕过 SQL，直接返回 rows。"""
        import db_archive

        conn = MagicMock()
        cur = MagicMock()
        ctx = MagicMock()
        ctx.__enter__.return_value = cur
        ctx.__exit__.return_value = False
        conn.cursor.return_value = ctx
        cur.fetchone.side_effect = [{"total": len(rows)}] + [None]
        cur.fetchall.return_value = rows
        monkeypatch.setattr(db_archive, "_get_conn", lambda: conn)
        return db_archive.get_conversation_messages("conv-x")

    def test_top_level_artifacts_and_attachments(self, monkeypatch):
        rows = [
            {
                "id": 1, "conversation_id": "conv-x", "message_id": "m1",
                "role": "user", "content": "hi",
                "metadata_json": '{"attachments": [{"file_id": "f1", "name": "a.csv"}]}',
                "created_at": "2026-08-19 10:00:00", "user_id": 1,
            },
            {
                "id": 2, "conversation_id": "conv-x", "message_id": "m2",
                "role": "assistant", "content": "done",
                "metadata_json": '{"artifacts": [{"name": "c.png", "ext": "png"}]}',
                "created_at": "2026-08-19 10:00:01", "user_id": 1,
            },
        ]
        result = self._fake_db_archive(monkeypatch, rows)
        data = result["data"]
        assert data[0]["attachments"][0]["file_id"] == "f1"
        assert data[0]["artifacts"] is None
        assert data[1]["artifacts"][0]["name"] == "c.png"
        assert data[1]["attachments"] is None

    def test_plain_message_all_none(self, monkeypatch):
        rows = [{
            "id": 1, "conversation_id": "conv-x", "message_id": "m1",
            "role": "user", "content": "hi",
            "metadata_json": '{"type": "chat_stream"}',
            "created_at": "2026-08-19 10:00:00", "user_id": 1,
        }]
        result = self._fake_db_archive(monkeypatch, rows)
        row = result["data"][0]
        assert row["artifacts"] is None and row["attachments"] is None
        # report_links 字段已彻底移除
        assert "report_links" not in row


# ═══════════════════════════════════════════════════════════════
# 附：对外基础 URL 解析（get_public_base_url）
# ═══════════════════════════════════════════════════════════════

class _FakeRequest:
    def __init__(self, headers=None, base_url="http://127.0.0.1:8000/"):
        self.headers = headers or {}
        self.base_url = base_url


class TestGetPublicBaseUrl:
    def test_env_public_base_url_wins(self, portal_env, monkeypatch):
        """PUBLIC_BASE_URL 固定后，无论请求来自何处都用公网地址（永久保持）。"""
        portal, _, _ = portal_env
        monkeypatch.setattr(portal, "PUBLIC_BASE_URL", "http://121.196.159.135:8000")
        assert portal.get_public_base_url(_FakeRequest()) == "http://121.196.159.135:8000"
        # 带反代头的请求也被环境变量覆盖
        proxied = _FakeRequest(headers={"x-forwarded-host": "other.example.com"})
        assert portal.get_public_base_url(proxied) == "http://121.196.159.135:8000"

    def test_forwarded_host_used_when_no_env(self, portal_env, monkeypatch):
        portal, _, _ = portal_env
        monkeypatch.setattr(portal, "PUBLIC_BASE_URL", "")
        req = _FakeRequest(headers={
            "x-forwarded-host": "121.196.159.135:8000",
            "x-forwarded-proto": "http",
        })
        assert portal.get_public_base_url(req) == "http://121.196.159.135:8000"

    def test_falls_back_to_request_host(self, portal_env, monkeypatch):
        portal, _, _ = portal_env
        monkeypatch.setattr(portal, "PUBLIC_BASE_URL", "")
        req = _FakeRequest(base_url="http://121.196.159.135:8000/")
        assert portal.get_public_base_url(req) == "http://121.196.159.135:8000"

    def test_upload_url_uses_public_base_url(self, portal_env, monkeypatch):
        """端到端：设置 PUBLIC_BASE_URL 后上传响应的 url host 即公网地址。"""
        portal, client, _ = portal_env
        monkeypatch.setattr(portal, "PUBLIC_BASE_URL", "http://121.196.159.135:8000")
        resp = client.post(
            "/api/chat/upload",
            headers={"Authorization": "Bearer good"},
            files=[("files", ("a.csv", b"1", "text/csv"))],
        )
        url = resp.json()["files"][0]["url"]
        assert url.startswith("http://121.196.159.135:8000/download?")


# ═══════════════════════════════════════════════════════════════
# 附：请求模型契约
# ═══════════════════════════════════════════════════════════════

class TestRequestModelContract:
    def test_chat_request_has_attachments(self, server_mod):
        req = server_mod.ChatRequest(query="hi", attachments=["f-1"])
        assert req.attachments == ["f-1"]
        assert server_mod.ChatRequest(query="hi").attachments is None

    def test_chat_response_has_artifacts(self, server_mod):
        resp = server_mod.ChatResponse(
            answer="ok", elapsed_ms=1.0, thread_id="t", intent="chat",
            tool_calls=[], llm_call_count=0, tool_call_count=0,
            event_count=1, message_count=1,
        )
        assert resp.artifacts is None
        resp2 = server_mod.ChatResponse(
            answer="ok", elapsed_ms=1.0, thread_id="t", intent="chat",
            tool_calls=[], llm_call_count=0, tool_call_count=0,
            event_count=1, message_count=1,
            artifacts=[{"name": "a.png", "url": "u"}],
        )
        assert resp2.artifacts[0]["name"] == "a.png"
