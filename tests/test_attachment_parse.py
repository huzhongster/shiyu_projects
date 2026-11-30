#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""多媒体附件解析链路验收脚本（doc_parse / attachment_parse）。

设计原则
--------
1. **纯离线。** 不连大模型、不发 HTTP 请求。图片走视觉模型那一段不在这里测
   （``mm_runtime`` 需要外部 API），这里只锁「解析器永不抛异常 + 输出结构稳定」。
2. **临时文件自清理。** 所有样例文件写在 ``tempfile.mkdtemp()`` 里，退出时
   ``shutil.rmtree``；DB 相关的用例若真的写了 ``cc_chat_attachment``，结束时
   按 ``file_id`` 删行并删落盘文件（共享仓库不留痕）。
3. **锁契约，不锁文案。** 断言的是「CSV 行数 = 数据行数」「xlsx 的 sheet 数」
   「解析失败必须给出 ``error`` 而不是抛异常」这类调用方依赖的不变式。
4. **DB 缺失时优雅降级。** MySQL 连不上时只跳过「入库/回读」用例，
   纯解析与 DTO 组装的用例照常跑。

用法::

    python tests/test_attachment_parse.py        # 全量
    python tests/test_attachment_parse.py -v     # 打印每条断言明细

环境变量::

    CC_PY_BIN   解释器（默认 /root/anaconda3/envs/shiyu/bin/python，不存在
                则回落 ``sys.executable``）—— 因为本脚本自身会 import
                langchain/openpyxl 之类的项目依赖。
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import doc_parse as DP                    # noqa: E402
from core import attachment_parse as AP             # noqa: E402
from core import attachment_repo as AR              # noqa: E402
from core import attachments as ATT                 # noqa: E402

RESULTS: List[Tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str = "") -> None:
    RESULTS.append((bool(ok), name, detail))


class Sandbox:
    """临时目录，退出时删除。"""

    def __init__(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="cc_attach_test_"))

    def file(self, name: str, data: bytes) -> Path:
        p = self.dir / name
        p.write_bytes(data)
        return p

    def __enter__(self) -> "Sandbox":
        return self

    def __exit__(self, *exc: object) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)


# ---------------------------------------------------------------- 限额配置
def test_limits() -> None:
    cfg = AP.limits()
    for key in ("max_images", "max_docs", "max_files", "max_mb", "max_image_mb",
                "inline_chars", "inline_total_chars", "inline_table_rows", "inline_sheets",
                "max_doc_images", "doc_image_chars", "doc_image_min_bytes",
                "parse_timeout_s", "mm_timeout_s", "ttl_days"):
        check(key in cfg, f"limits 含 {key}", str(sorted(cfg)))
    check(int(cfg.get("max_images") or 0) >= 1, "max_images >= 1", str(cfg.get("max_images")))
    check(int(cfg.get("max_docs") or 0) >= 1, "max_docs >= 1", str(cfg.get("max_docs")))
    check(int(cfg.get("max_files") or 0) >= int(cfg.get("max_images") or 0),
          "max_files 总量兑底不小图片限额", f"{cfg.get('max_files')} vs {cfg.get('max_images')}")
    check(int(cfg.get("max_doc_images") or 0) >= 1, "max_doc_images >= 1",
          str(cfg.get("max_doc_images")))
    check(int(cfg.get("inline_chars") or 0) < int(cfg.get("inline_total_chars") or 0),
          "单附件上限 < 本轮总上限",
          f"{cfg.get('inline_chars')} vs {cfg.get('inline_total_chars')}")

    pub = ATT.public_limits()
    for key in ("maxImages", "maxDocs", "maxFiles", "maxMb", "maxImageMb", "allowedExts"):
        check(key in pub, f"public_limits 含 {key}", str(sorted(pub)))
    # 前端 ACCEPT 用的就是这份后缀表：必须都是小写带点，且不含 .doc/.xls 这类解析器不支持的老格式
    exts = pub.get("allowedExts") or []
    check(all(str(e).startswith(".") and str(e) == str(e).lower() for e in exts),
          "allowedExts 全为小写带点后缀", str(exts))
    check(".doc" not in exts and ".xls" not in exts,
          "不含解析器不支持的 .doc/.xls", str(exts))


# ---------------------------------------------------------------- 纯文本类
def test_plain_text(sb: Sandbox) -> None:
    p = sb.file("note.md", "# 标题\n\n压铸机 11# 循环时间偏高。\n第二行。\n".encode())
    out = DP.parse_file(p, ".md")
    check(out.get("ok") is True, "markdown 解析成功", str(out.get("error")))
    check(out.get("format") == "markdown", "format=markdown", str(out.get("format")))
    check("循环时间偏高" in str(out.get("text")), "正文包含原文")
    check(int(out.get("chars") or 0) > 0, "chars > 0", str(out.get("chars")))
    check(int(out.get("rows") or 0) == str(out.get("text") or "").count("\n") + 1,
          "rows = 文本行数", str(out.get("rows")))

    # 非 UTF-8 要能兜住，且给出 warning 而不是报错
    gbk = sb.file("gbk.txt", "中文内容".encode("gbk"))
    out2 = DP.parse_file(gbk, ".txt")
    check(out2.get("ok") is True, "GBK 文本不报错", str(out2.get("error")))
    check("中文内容" in str(out2.get("text")), "GBK 文本正确解码", str(out2.get("warnings")))


def test_csv(sb: Sandbox) -> None:
    lines = ["设备,点位,值"] + [f"11#布勒,PW_{i},{i}.5" for i in range(40)]
    p = sb.file("t.csv", ("\n".join(lines) + "\n").encode())
    out = DP.parse_file(p, ".csv")
    check(out.get("ok") is True, "CSV 解析成功", str(out.get("error")))
    check(out.get("format") == "csv", "format=csv", str(out.get("format")))
    check(int(out.get("rows") or 0) == 40, "csv rows = 数据行数（不含表头）",
          str(out.get("rows")))
    tables = out.get("tables") or []
    check(len(tables) == 1, "csv 产出 1 张表", str(len(tables)))
    if tables:
        t = tables[0]
        check(t.get("cols") == 3, "表列数 = 3", str(t.get("cols")))
        check(int(t.get("rows") or 0) == 40, "表 rows = 40", str(t.get("rows")))
        # 预览只放前若干行，长表靠 attachment_read 读——这是「不撑爆 Prompt」的前提
        check(len(t.get("preview") or []) <= 60, "预览行数受限",
              str(len(t.get("preview") or [])))

    # 分号 / 制表符分隔也要自动识别
    p2 = sb.file("semi.csv", "a;b;c\n1;2;3\n4;5;6\n".encode())
    out2 = DP.parse_file(p2, ".csv")
    t2 = (out2.get("tables") or [{}])[0]
    check(t2.get("cols") == 3, "分号分隔可识别", str(t2.get("cols")))


def test_json_html(sb: Sandbox) -> None:
    p = sb.file("d.json", json.dumps({"lines": [{"id": 1}], "ok": True}).encode())
    out = DP.parse_file(p, ".json")
    check(out.get("ok") is True, "JSON 解析成功", str(out.get("error")))
    check("\"lines\"" in str(out.get("text")), "JSON 正文含键名")

    bad = sb.file("bad.json", b"{not json")
    out2 = DP.parse_file(bad, ".json")
    check(out2.get("ok") is False, "非法 JSON → ok=False", str(out2.get("ok")))
    check(bool(out2.get("error")), "非法 JSON 给出 error", str(out2.get("error")))
    check(bool(out2.get("text")), "非法 JSON 仍保留原文（不丢内容）")

    html = sb.file("r.html", b"<html><body><h1>SPC</h1><p>CPK=1.12</p>"
                              b"<script>var a=1</script></body></html>")
    out3 = DP.parse_file(html, ".html")
    check(out3.get("ok") is True, "HTML 解析成功", str(out3.get("error")))
    text = str(out3.get("text") or "")
    check("SPC" in text and "CPK=1.12" in text, "HTML 正文提取", text[:80])
    check("var a=1" not in text, "HTML 脚本内容被剔除", text[:80])


# ---------------------------------------------------------------- 二进制类
def test_xlsx(sb: Sandbox) -> None:
    try:
        from openpyxl import Workbook  # type: ignore
    except ImportError:
        check(True, "跳过 xlsx（openpyxl 未安装）")
        return
    wb = Workbook()
    ws = wb.active
    ws.title = "班次"
    ws.append(["班次", "产量", "不良"])
    for i in range(25):
        ws.append([f"班{i % 3 + 1}", 1000 + i, i % 7])
    ws2 = wb.create_sheet("参数")
    ws2.append(["参数", "值"])
    ws2.append(["压射速度", 3.2])
    p = sb.dir / "t.xlsx"
    wb.save(p)

    out = DP.parse_file(p, ".xlsx")
    check(out.get("ok") is True, "xlsx 解析成功", str(out.get("error")))
    check(int(out.get("sheets") or 0) == 2, "sheet 数 = 2", str(out.get("sheets")))
    check(int(out.get("rows") or 0) == 26, "rows = 各表数据行合计（25+1）",
          str(out.get("rows")))
    tables = out.get("tables") or []
    check([t.get("name") for t in tables] == ["班次", "参数"], "表名按顺序保留",
          str([t.get("name") for t in tables]))
    text = str(out.get("text") or "")
    check("班次" in text and "压射速度" in text, "正文含表头", text[:80])
    check("attachment_read" in text, "长表给出精读提示", text[:160])
    from core import attachment_parse as AP  # noqa: E402
    summary = AP._summary_for(
        {"file_id": "abc"}, out,
        {"inline_table_rows": 20, "inline_sheets": 3, "inline_chars": 6000},
    )
    check("selector=" in summary and "offset=0" in summary,
          "摘要提示 selector + offset=0", summary[-260:])

    # attachment_read 走 full=True：应能读到第 25 行和第二个 sheet
    full = DP.parse_file(p, ".xlsx", full=True)
    full_text = str(full.get("text") or "")
    check(full.get("ok") is True, "xlsx full 解析成功", str(full.get("error")))
    check("1024" in full_text, "full=True 读取超过内联 20 行", full_text[-160:])
    check("[参数]" in full_text, "full=True 读取第二个 sheet", full_text[-160:])
    check(not (full.get("tables") or []), "full=True 不构建大表预览",
          str(len(full.get("tables") or [])))


def test_docx(sb: Sandbox) -> None:
    try:
        from docx import Document  # type: ignore
    except ImportError:
        check(True, "跳过 docx（python-docx 未安装）")
        return
    doc = Document()
    doc.add_heading("质量异常分析", level=1)
    doc.add_paragraph("问题描述：11# 压铸机循环时间连续 3 天偏高。")
    table = doc.add_table(rows=3, cols=3)
    for r, row in enumerate([["班次", "均值", "结论"],
                             ["白班", "78.2", "偏高"],
                             ["夜班", "76.9", "正常"]]):
        for c, val in enumerate(row):
            table.cell(r, c).text = val
    big = doc.add_table(rows=26, cols=2)
    for r in range(26):
        big.cell(r, 0).text = "序号" if r == 0 else str(r)
        big.cell(r, 1).text = "值" if r == 0 else str(1000 + r - 1)
    p = sb.dir / "t.docx"
    doc.save(p)

    out = DP.parse_file(p, ".docx")
    check(out.get("ok") is True, "docx 解析成功", str(out.get("error")))
    text = str(out.get("text") or "")
    check("# 质量异常分析" in text, "标题保留层级（# 前缀）", text[:60])
    check("循环时间连续 3 天偏高" in text, "段落正文提取", text[:120])
    check("| 班次 | 均值 | 结论" not in text and "班次 | 均值 | 结论" in text,
          "表格序列化为 | 分隔文本", text[-200:])
    check(len(out.get("tables") or []) == 2, "docx 识别 2 张表",
          str(len(out.get("tables") or [])))
    check("1024" not in text, "内联摘要不展开第 25 行", text[-160:])

    full = DP.parse_file(p, ".docx", full=True)
    full_text = str(full.get("text") or "")
    check(full.get("ok") is True, "docx full 解析成功", str(full.get("error")))
    check("1024" in full_text, "full=True 读取表格第 25 行", full_text[-160:])
    check("[表格1]" in full_text and "[表格2]" in full_text,
          "full=True 保留多张表的序号", full_text[:200])
    check(not (full.get("tables") or []), "docx full=True 不构建大表预览",
          str(len(full.get("tables") or [])))


#: 1×1 像素 PNG（最小合法文件，供 python-docx 写入内嵌图片）
_PNG_1PX = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGA"
    "hKmMIQAAAABJRU5ErkJggg=="
)


def test_docx_images(sb: Sandbox) -> None:
    """docx 内嵌图片：抽出字节 → 可选随 include_images 返回 → 正文留占位。"""
    try:
        from docx import Document  # type: ignore
    except ImportError:
        check(True, "跳过 docx 图片（python-docx 未安装）")
        return
    import base64

    img_path = sb.dir / "tiny.png"
    img_path.write_bytes(base64.b64decode(_PNG_1PX))
    doc = Document()
    doc.add_paragraph("带图文档正文")
    try:
        doc.add_picture(str(img_path))
    except Exception as exc:  # noqa: BLE001 - 极简 PNG 个别版本不认，跳过即可
        check(True, f"跳过 docx 图片（python-docx 不接受测试图：{type(exc).__name__}）")
        return
    p = sb.dir / "with_image.docx"
    doc.save(p)

    limits = {"doc_image_min_bytes": 0, "max_doc_images": 10}
    out = DP.parse_file(p, ".docx", limits, include_images=True)
    check(out.get("ok") is True, "含图 docx 解析成功", str(out.get("error")))
    imgs = out.get("images") or []
    check(len(imgs) == 1, "抽出 1 张内嵌图片", str(len(imgs)))
    check(bool(imgs and imgs[0].get("data")), "include_images=True 时附带图片字节",
          str(imgs[:1]))
    check(bool(imgs and str(imgs[0].get("mime") or "").startswith("image/")),
          "图片 MIME 正确", str(imgs[:1]))
    text = str(out.get("text") or "")
    check("文档内图片1" in text, "正文含图片占位", text[-160:])
    check(any("图片" in w for w in (out.get("warnings") or [])), "给出图片统计告警",
          str(out.get("warnings")))

    # 不要求图片时不应带字节：attachment_read / 全文缓存走这条，别把图片留在内存
    out2 = DP.parse_file(p, ".docx", limits)
    imgs2 = out2.get("images") or []
    check(len(imgs2) == 1 and not imgs2[0].get("data"),
          "include_images=False 时只留元数据", str(imgs2[:1]))

    # 过小的图片视为图标跳过
    out3 = DP.parse_file(p, ".docx", {"doc_image_min_bytes": 10 ** 9})
    check(not (out3.get("images") or []), "小图（图标）被跳过", str(out3.get("images")))


def test_pdf_and_unknown(sb: Sandbox) -> None:
    try:
        from pypdf import PdfWriter  # type: ignore
    except ImportError:
        check(True, "跳过 pdf（pypdf 未安装）")
    else:
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        p = sb.dir / "blank.pdf"
        with open(p, "wb") as fh:
            writer.write(fh)
        out = DP.parse_file(p, ".pdf")
        # 空白页没有文本层：不能崩，必须明确告诉调用方「疑似扫描件」
        check(out.get("ok") is True, "空白 PDF 不抛异常", str(out.get("error")))
        check(int(out.get("pages") or 0) == 1, "pdf 页数 = 1", str(out.get("pages")))
        check(any("没有文本层" in w or "扫描" in w for w in (out.get("warnings") or [])),
              "空白 PDF 给出扫描件告警", str(out.get("warnings")))

    old = sb.file("a.doc", b"\xd0\xcf\x11\xe0")
    out2 = DP.parse_file(old, ".doc")
    check(out2.get("ok") is False, ".doc 明确不支持（ok=False）", str(out2.get("ok")))
    check("docx" in str(out2.get("error")), ".doc 报错文案提示转 .docx",
          str(out2.get("error")))

    missing = DP.parse_file(sb.dir / "nope.txt", ".txt")
    check(missing.get("ok") is False, "文件不存在 → ok=False", str(missing.get("ok")))
    check(bool(missing.get("error")), "文件不存在给出 error", str(missing.get("error")))


# ---------------------------------------------------------------- 组装与 DTO
def test_dto_and_desc() -> None:
    row = {
        "file_id": "abcdef123456", "name": "t.xlsx", "ext": ".xlsx",
        "kind": "document", "mime": "application/vnd.ms-excel",
        "bytes": 2048, "status": "sent", "parse_status": "ready",
        "parse_format": "xlsx", "pages": 0, "sheets": 2, "row_count": 26,
        "chars": 900, "summary": "Excel 工作簿 · 2 张表\n| A | B |",
        "parse_error": None, "stored_path": "data/uploads/t/x.xlsx",
        "created_at": "2026-01-01 00:00:00",
    }
    dto = AP.to_dto(row) or {}
    # DB 列名是 row_count（避开 MySQL 保留字 ROWS），对外契约仍是 rows
    check(dto.get("rows") == 26, "DTO 把 row_count 映射成 rows", str(dto.get("rows")))
    check(dto.get("parseStatus") == "ready", "DTO 用驼峰 parseStatus",
          str(dto.get("parseStatus")))
    check(dto.get("file_id") == "abcdef123456", "DTO 保留 file_id")
    check(str(dto.get("previewUrl") or "").startswith("/download?filename="),
          "DTO previewUrl 走同源下载代理", str(dto.get("previewUrl")))

    check("2 张表" in AP._desc(row), "描述含表数", AP._desc(row))
    check(AP._summary_line(row) == "Excel 工作簿 · 2 张表", "摘要首行",
          AP._summary_line(row))

    img = dict(row, kind="image", parse_format="image", summary="图片：控制图，CPK=1.12")
    check(AP._desc(img).startswith("图片"), "图片描述前缀", AP._desc(img))


def test_active_whitelist() -> None:
    aid = f"test{uuid.uuid4().hex[:8]}"
    check(AP._is_active(aid) is False, "未激活的 id 不在白名单")
    AP.activate([aid])
    check(AP._is_active(aid) is True, "activate 后可读（read_slice 的前置条件）")
    check(aid in AP.active_ids(), "active_ids 含已激活 id")

    res = AP.read_slice("nonexistent0000", offset=0, limit=5)
    check(res.get("ok") is False, "未知 attachment_id → ok=False", str(res.get("ok")))
    check(bool(res.get("error")), "未知 attachment_id 给出 error", str(res.get("error")))

    res2 = AP.read_slice("", offset=0, limit=5)
    check(res2.get("ok") is False, "空 id → ok=False", str(res2.get("error")))


# ---------------------------------------------------------------- 入库链路（需 DB）
def _db_ready() -> bool:
    try:
        AR.counts()
        return True
    except Exception as exc:  # noqa: BLE001
        check(True, f"跳过入库用例（MySQL 不可用：{type(exc).__name__}）")
        return False


def test_ingest_roundtrip() -> None:
    if not _db_ready():
        return
    data = ("设备,点位,值\n" + "\n".join(f"11#布勒,PW_{i},{i}" for i in range(200))).encode()
    dto: Optional[Dict[str, Any]] = None
    path: Optional[str] = None
    try:
        dto = AP.ingest_bytes(None, "roundtrip.csv", data)
        path = str(dto.get("path") or "")
        check(bool(dto.get("file_id")), "上传返回 file_id", str(dto))
        check(dto.get("parseStatus") == "ready", "解析完成（parseStatus=ready）",
              str(dto.get("parseStatus")))
        check(dto.get("format") == "csv", "解析格式 = csv", str(dto.get("format")))
        check(dto.get("rows") == 200, "行数入库正确（row_count）", str(dto.get("rows")))
        check(bool(dto.get("summaryLine")), "有摘要首行", str(dto.get("summaryLine")))

        ctx = AP.build_context("", [str(dto["file_id"])])
        check(int(ctx.get("chars") or 0) > 0, "build_context 产出正文",
              str(ctx.get("chars")))
        check(len(ctx.get("events") or []) == 1, "每个附件一条 attachment_parse 事件",
              str(len(ctx.get("events") or [])))
        ev = (ctx.get("events") or [{}])[0]
        check(ev.get("type") == "attachment_parse", "事件 type 正确", str(ev.get("type")))
        check(ev.get("parse_status") == "ready", "事件带 parse_status",
              str(ev.get("parse_status")))
        check("附件 1" in str(ctx.get("text")), "Prompt 正文带「附件 N」编号",
              str(ctx.get("text"))[:80])
        check(len(ctx.get("items") or []) == 1, "items 返回 DTO（前端气泡用）")

        sl = AP.read_slice(str(dto["file_id"]), offset=0, limit=3)
        check(sl.get("ok") is True, "ingest 后即可 attachment_read", str(sl.get("error")))
        check(sl.get("total") == 201, "文本总行数 = 表头 + 200 行", str(sl.get("total")))
        check(len(str(sl.get("text") or "").splitlines()) == 3, "limit 生效",
              str(len(str(sl.get("text") or "").splitlines())))

        sel = AP.read_slice(str(dto["file_id"]), selector="roundtrip.csv", offset=0, limit=2)
        check(sel.get("ok") is True, "selector 命中表格块", str(sel.get("error")))

        ctx2 = AP.build_context("", ["ghost00000000"])
        check(bool(ctx2.get("missing")), "无效附件 id 进 missing 而不是抛异常",
              str(ctx2.get("missing")))
    finally:
        if dto and dto.get("file_id"):
            try:
                AR.delete(str(dto["file_id"]))
            except Exception:  # noqa: BLE001  # pragma: no cover
                pass
        if path:
            full = ROOT / path
            if full.is_file():
                full.unlink()
            parent = full.parent
            if parent.is_dir() and not any(parent.iterdir()):
                shutil.rmtree(parent, ignore_errors=True)


# ---------------------------------------------------------------- 入口
def main(argv: List[str]) -> int:
    verbose = "-v" in argv or "--verbose" in argv
    with Sandbox() as sb:
        tests = [
            test_limits,
            lambda: test_plain_text(sb),
            lambda: test_csv(sb),
            lambda: test_json_html(sb),
            lambda: test_xlsx(sb),
            lambda: test_docx(sb),
            lambda: test_docx_images(sb),
            lambda: test_pdf_and_unknown(sb),
            test_dto_and_desc,
            test_active_whitelist,
            test_ingest_roundtrip,
        ]
        for fn in tests:
            before = len(RESULTS)
            name = getattr(fn, "__name__", "lambda")
            try:
                fn()
            except Exception as exc:  # noqa: BLE001
                check(False, f"{name} 未抛异常", f"{type(exc).__name__}: {exc}")
            for ok, msg, detail in RESULTS[before:]:
                if ok and not verbose:
                    continue
                mark = "✓" if ok else "✗"
                print(f"  {mark} {msg}" + (f"  [{detail}]" if detail and not ok else ""))

    failed = [r for r in RESULTS if not r[0]]
    print(f"\n断言 {len(RESULTS)} 条 | 通过 {len(RESULTS) - len(failed)} | 失败 {len(failed)}")
    if failed:
        print("\n失败明细：")
        for _, msg, detail in failed:
            print(f"  ✗ {msg}  [{detail}]")
        return 1
    print("总判定：通过 ✓")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
