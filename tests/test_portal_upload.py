# -*- coding: utf-8 -*-
"""附件上传全链路（multipart）—— 落盘 / 预览 / 下载 / 删除（**零外部依赖**）。

附件是「把 Excel 甩给 AI」的入口，最容易出事的两点：

* 一个不合规文件**不能**让整批上传失败（前端要能说「3 个成功，那个 .exe 不行」）；
* 上传过的东西**必须**能删干净，否则 ``data/uploads/`` 会无限长。

用例自己清理，跑多少遍都不留垃圾。
"""
from __future__ import annotations

import io
from typing import Any, Iterator

import pytest

from core import attachment_store
from tests.conftest import assert_envelope

THREAD = "pytest-attach-e2e"

CSV_BODY = "Code,Torque\nP001,9.98\nP002,10.02\n".encode("utf-8")
TXT_BODY = "这是一份说明文件。".encode("utf-8")


def _files() -> list[Any]:
    return [
        ("files", ("扭矩抽样.csv", CSV_BODY, "text/csv")),
        ("files", ("说明.txt", TXT_BODY, "text/plain")),
    ]


@pytest.fixture()
def clean_thread() -> Iterator[str]:
    """只清本用例自己的会话目录 —— **绝不** prune 全库附件。

    ``prune(days=0, dry_run=False)`` 会把所有会话里超过保留期的附件删掉，
    那是把测试的副作用撒到真实数据上。先清后清，两次都只针对 ``THREAD``。
    """

    def wipe() -> None:
        for item in attachment_store.list_files(THREAD):
            attachment_store.delete(THREAD, item["stored_name"])
        # 空的会话目录也带走（rmdir 对非空目录会失败，正好当保险）
        try:
            (attachment_store.UPLOAD_ROOT / THREAD).rmdir()
        except OSError:
            pass

    wipe()
    yield THREAD
    wipe()


def test_upload_then_download_then_delete(client: Any, clean_thread: str) -> None:
    response = client.post(f"/api/v1/portal/upload?thread_id={clean_thread}", files=_files())
    data = assert_envelope(response.json())
    saved = data["saved"]
    assert len(saved) == 2 and data["thread_id"] == clean_thread

    csv_record = next(item for item in saved if item["name"].endswith(".csv"))
    assert csv_record["file_id"]
    assert csv_record["kind"] == "document"
    assert csv_record["format"] == "csv"
    assert csv_record["parseStatus"] == "ready"
    assert csv_record["bytes"] == len(CSV_BODY)
    assert csv_record["sha256"]
    # 预览让前端不下载也能看到内容（Excel 表头乱码问题在这一层就暴露）
    assert "Torque" in csv_record["preview"]
    assert "CSV" in csv_record["summaryLine"]

    listing = assert_envelope(client.get(f"/api/v1/portal/files?thread_id={clean_thread}").json())
    assert len(listing) == 2

    downloaded = client.get(f"/api/v1/portal/files/{clean_thread}/{csv_record['stored_name']}")
    assert downloaded.status_code == 200
    assert "Torque" in downloaded.content.decode("utf-8-sig")

    inline = client.get(
        f"/api/v1/portal/files/{clean_thread}/{csv_record['stored_name']}?inline=1"
    )
    assert inline.status_code == 200
    assert inline.headers["content-disposition"].startswith("inline")

    for item in saved:
        assert_envelope(
            client.delete(f"/api/v1/portal/files/{clean_thread}/{item['stored_name']}").json()
        )
    assert assert_envelope(client.get(f"/api/v1/portal/files?thread_id={clean_thread}").json()) == []


def test_one_bad_file_does_not_kill_the_batch(client: Any, clean_thread: str) -> None:
    files = [
        ("files", ("好的.csv", CSV_BODY, "text/csv")),
        ("files", ("脚本.exe", b"MZ\x90\x00", "application/octet-stream")),
    ]
    data = assert_envelope(client.post(f"/api/v1/portal/upload?thread_id={clean_thread}", files=files).json())
    assert len(data["saved"]) == 1
    assert data["skipped"] and data["skipped"][0]["name"] == "脚本.exe"


def test_upload_xlsx_is_parsed_as_table(client: Any, clean_thread: str) -> None:
    """现场最常甩过来的就是 .xlsx —— 它必须真的被解析成表格，不是"不支持"。"""
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "扭矩"
    sheet.append(["工位", "扭矩(Nm)"])
    sheet.append(["OP10", 9.98])
    buffer = io.BytesIO()
    book.save(buffer)
    body = buffer.getvalue()

    files = [("files", ("扭矩抽样.xlsx", body, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))]
    response = client.post(f"/api/v1/portal/upload?thread_id={clean_thread}", files=files)
    assert response.status_code == 200, response.text
    saved = assert_envelope(response.json())["saved"]
    assert len(saved) == 1
    record = saved[0]
    assert record["file_id"]
    assert record["kind"] == "document"
    assert record["format"] == "xlsx"
    assert record["parseStatus"] == "ready"
    assert record["rows"] == 1
    assert "扭矩" in record["preview"]
    assert "Excel 工作簿" in record["summaryLine"]


def test_upload_pptx_is_parsed_as_presentation(client: Any, clean_thread: str) -> None:
    from pptx import Presentation

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "扭矩评审"
    slide.placeholders[1].text = "OP20 扭矩偏低"
    buffer = io.BytesIO()
    prs.save(buffer)

    files = [(
        "files",
        ("评审.pptx", buffer.getvalue(),
         "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
    )]
    data = assert_envelope(client.post(f"/api/v1/portal/upload?thread_id={clean_thread}", files=files).json())
    record = data["saved"][0]
    assert record["kind"] == "document"
    assert record["format"] == "pptx"
    assert record["parseStatus"] == "ready"
    assert record["pages"] == 1
    assert "扭矩评审" in record["preview"]


def test_over_quota_files_are_skipped_not_whole_batch(client: Any, clean_thread: str) -> None:
    """21 个文档：前 10 个正常保存，其余进 skipped，响应仍是 200 而不是整批 400。"""
    files = [
        ("files", (f"批次{i:02d}.csv", f"A,B\n{i},{i * 2}\n".encode("utf-8"), "text/csv"))
        for i in range(21)
    ]
    response = client.post(f"/api/v1/portal/upload?thread_id={clean_thread}", files=files)
    assert response.status_code == 200, response.text
    data = assert_envelope(response.json())
    assert len(data["saved"]) == 10
    assert len(data["skipped"]) == 11
    assert "文档最多" in data["skipped"][0]["message"]


def test_total_quota_is_20_files(
    client: Any, clean_thread: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """10 张图片 + 10 个文档正好 20 个；第 21 个进 skipped。"""
    from core import attachment_parse

    monkeypatch.setattr(
        attachment_parse.mm_runtime,
        "describe_image",
        lambda path, **kwargs: {"ok": True, "text": "图片内容", "error": None},
    )
    files = [
        ("files", (f"图{i:02d}.png", b"\x89PNG\r\n\x1a\n" + str(i).encode(), "image/png"))
        for i in range(10)
    ]
    files += [
        ("files", (f"文档{i:02d}.csv", f"A,B\n{i},{i}\n".encode("utf-8"), "text/csv"))
        for i in range(10)
    ]
    files.append(("files", ("多余.csv", b"A,B\n99,99\n", "text/csv")))

    data = assert_envelope(
        client.post(f"/api/v1/portal/upload?thread_id={clean_thread}", files=files).json()
    )
    assert len(data["saved"]) == 20
    assert len(data["skipped"]) == 1
    assert sum(1 for r in data["saved"] if r["kind"] == "image") == 10
    assert sum(1 for r in data["saved"] if r["kind"] == "document") == 10


def test_image_and_document_quotas_are_independent(
    client: Any, clean_thread: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from core import attachment_parse

    monkeypatch.setattr(
        attachment_parse.mm_runtime,
        "describe_image",
        lambda path, **kwargs: {"ok": True, "text": "图片内容", "error": None},
    )
    # 11 张图片 + 1 个文档：图片配额 10，文档不受图片配额影响
    files = [
        ("files", (f"图{i:02d}.png", b"\x89PNG\r\n\x1a\n" + str(i).encode(), "image/png"))
        for i in range(11)
    ]
    files.append(("files", ("说明.csv", b"A,B\n1,2\n", "text/csv")))

    data = assert_envelope(
        client.post(f"/api/v1/portal/upload?thread_id={clean_thread}", files=files).json()
    )
    assert len(data["saved"]) == 11, "10 张图片 + 1 个文档"
    assert len(data["skipped"]) == 1
    assert "图片最多" in data["skipped"][0]["message"]
    assert sum(1 for r in data["saved"] if r["kind"] == "image") == 10
    assert sum(1 for r in data["saved"] if r["kind"] == "document") == 1


def test_document_quota_is_independent_from_images(
    client: Any, clean_thread: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from core import attachment_parse

    monkeypatch.setattr(
        attachment_parse.mm_runtime,
        "describe_image",
        lambda path, **kwargs: {"ok": True, "text": "图片内容", "error": None},
    )
    files = [
        ("files", (f"文档{i:02d}.csv", f"A,B\n{i},{i}\n".encode("utf-8"), "text/csv"))
        for i in range(11)
    ]
    files.append(("files", ("图.png", b"\x89PNG\r\n\x1a\nunique", "image/png")))

    data = assert_envelope(
        client.post(f"/api/v1/portal/upload?thread_id={clean_thread}", files=files).json()
    )
    assert len(data["saved"]) == 11, "10 个文档 + 1 张图片"
    assert len(data["skipped"]) == 1
    assert "文档最多" in data["skipped"][0]["message"]


def test_same_name_files_are_all_saved(client: Any, clean_thread: str) -> None:
    files = [
        ("files", ("同名.csv", f"A,B\n{i},{i}\n".encode("utf-8"), "text/csv"))
        for i in range(3)
    ]
    data = assert_envelope(
        client.post(f"/api/v1/portal/upload?thread_id={clean_thread}", files=files).json()
    )
    assert len(data["saved"]) == 3
    stored = {item["stored_name"] for item in data["saved"]}
    assert len(stored) == 3, "同名文件必须落成不同的 stored_name"


def test_parse_failure_is_saved_not_rejected(client: Any, clean_thread: str) -> None:
    """损坏的 xlsx 也要落盘并标解析失败 —— 用户还能在会话里看到「这份读不出来」。"""
    files = [(
        "files",
        ("坏文件.xlsx", b"MZ\x90\x00not a workbook",
         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    )]
    data = assert_envelope(client.post(f"/api/v1/portal/upload?thread_id={clean_thread}", files=files).json())
    assert len(data["saved"]) == 1
    record = data["saved"][0]
    assert record["parseStatus"] == "failed"
    assert record["error"]
    assert "解析失败" in record["preview"]


def test_upload_image_uses_vision(
    client: Any, clean_thread: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from core import attachment_parse

    monkeypatch.setattr(
        attachment_parse.mm_runtime,
        "describe_image",
        lambda path, **kwargs: {"ok": True, "text": "图片类型：现场照片\n可见文字：扭矩 9.98", "error": None},
    )
    files = [("files", ("现场.png", b"\x89PNG\r\n\x1a\nfake", "image/png"))]
    data = assert_envelope(client.post(f"/api/v1/portal/upload?thread_id={clean_thread}", files=files).json())
    record = data["saved"][0]
    assert record["kind"] == "image"
    assert record["format"] == "image"
    assert record["parseStatus"] == "ready"
    assert "扭矩 9.98" in record["preview"]


def test_all_files_rejected_is_40001(client: Any, clean_thread: str) -> None:
    files = [("files", ("脚本.exe", b"MZ\x90\x00", "application/octet-stream"))]
    response = client.post(f"/api/v1/portal/upload?thread_id={clean_thread}", files=files)
    assert response.status_code == 400, response.text
    assert_envelope(response.json(), code=40001)


def test_missing_attachment_is_40401(client: Any, clean_thread: str) -> None:
    response = client.get(f"/api/v1/portal/files/{clean_thread}/no-such-file.csv")
    assert response.status_code == 404, response.text
    assert_envelope(response.json(), code=40401)


def test_limits_endpoint_matches_config(client: Any) -> None:
    data = assert_envelope(client.get("/api/v1/portal/limits").json())
    # 限额是**摊平**返回的（前端直接用，不必再剥一层）
    assert data["max_file_bytes"] == 100 * 1024 * 1024
    assert data["max_total_bytes"] == 200 * 1024 * 1024
    assert data["max_files_per_request"] >= 1
    assert data["multipart_available"] is True
    assert data["upload_root"]
    assert data["max_image_bytes"] > 0
    assert data["max_files_per_request"] == 20
    assert data["max_images_per_request"] == 10
    assert data["max_documents_per_request"] == 10
    assert ".png" in data["allowed_extensions"]
    assert {".pptx", ".ppt"} <= set(data["allowed_extensions"])
