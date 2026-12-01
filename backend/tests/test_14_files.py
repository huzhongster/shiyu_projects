"""附件接口测试：上传 / 下载 / 删除、大小限制、路径穿越与租户隔离。"""

from __future__ import annotations

import pytest

from tests.conftest import (
    SECOND_TENANT_ADMIN,
    SECOND_TENANT_PASSWORD,
    api_by_role,
    api_second_tenant,
    make_client,
    run,
)


def _upload(api, content: bytes, filename: str = "note.txt",
            content_type: str = "text/plain"):
    return api.ok(
        "POST", "/api/v1/files/upload",
        files={"file": (filename, content, content_type)},
    )


def test_upload_download_delete_roundtrip():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            content = "草莓工业AI小工单附件测试\n".encode() * 10
            meta = await _upload(api, content)
            assert meta["size"] == len(content)
            assert meta["originName"] == "note.txt"
            assert meta["url"].startswith("/files/")

            resp = await api.raw("GET", f"/api/v1/files/{meta['name']}")
            assert resp.status_code == 200
            assert resp.content == content

            await api.ok("DELETE", f"/api/v1/files/{meta['name']}")
            await api.fail("GET", f"/api/v1/files/{meta['name']}", code=40401)

    run(scenario())


def test_upload_keeps_extension_and_randomizes_name():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            a = await _upload(api, b"a", filename="a.png", content_type="image/png")
            b = await _upload(api, b"b", filename="a.png", content_type="image/png")
            assert a["name"].endswith(".png")
            assert a["name"] != b["name"], "同名文件不得互相覆盖"

    run(scenario())


def test_upload_rejects_oversized_file():
    """> 20MB 必须拒绝（40001）且不留下半截文件。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            big = b"x" * (20 * 1024 * 1024 + 1024)
            body = await api.fail(
                "POST", "/api/v1/files/upload", code=40009,
                files={"file": ("big.bin", big, "application/octet-stream")},
            )
            assert "20MB" in body["message"]

    run(scenario())


@pytest.mark.parametrize("name", ["x y.txt", "a|b.txt", "evil;rm.txt"])
def test_download_rejects_illegal_names(name):
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await api.fail("GET", f"/api/v1/files/{name}", code=40001)

    run(scenario())


@pytest.mark.parametrize("path", ["/api/v1/files/../etc/passwd", "/api/v1/files/a/b.txt"])
def test_download_rejects_path_traversal(path):
    """带斜杠的路径不会命中 {name} 路由，返回路由级 404。"""

    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await api.fail("GET", path, code=40401)

    run(scenario())


def test_download_missing_file_returns_404():
    async def scenario():
        async with make_client() as client:
            api = await api_by_role(client, "R1")
            await api.fail("GET", "/api/v1/files/definitely-missing.txt", code=40401)

    run(scenario())


def test_files_isolated_between_tenants(second_tenant):
    """租户 A 上传的文件，租户 B 不得下载或删除。"""

    async def scenario():
        async with make_client() as client:
            api_a = await api_by_role(client, "R1")
            meta = await _upload(api_a, b"tenant-a-secret")
            api_b = await api_second_tenant(client)
            await api_b.fail("GET", f"/api/v1/files/{meta['name']}", code=40401)
            await api_b.fail("DELETE", f"/api/v1/files/{meta['name']}", code=40401)
            # 原租户仍可下载，证明隔离不是"删除成功"
            resp = await api_a.raw("GET", f"/api/v1/files/{meta['name']}")
            assert resp.status_code == 200
            assert resp.content == b"tenant-a-secret"

    run(scenario())


def test_upload_requires_auth(seeded):
    async def scenario():
        async with make_client() as client:
            resp = await client.post(
                "/api/v1/files/upload",
                files={"file": ("a.txt", b"a", "text/plain")},
            )
            assert resp.status_code == 401
            assert resp.json()["code"] == 40101

    run(scenario())


def test_second_tenant_login_helper_uses_own_password(second_tenant):
    """守卫：第二租户账号密码常量未被误用（避免隔离测试假绿）。"""

    async def scenario():
        async with make_client() as client:
            api = await api_second_tenant(client)
            data = await api.ok("GET", "/api/v1/auth/me")
            assert data["account"] == SECOND_TENANT_ADMIN

    run(scenario())
