#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""产物交付链路（artifacts / pdf / 下载白名单）验收脚本。

设计原则
--------
1. **纯离线 + 自清理。** 不连大模型、不发 HTTP 请求；所有落盘文件写在
   ``log/output/_test_artifacts_*`` 临时会话目录里，结束时 ``shutil.rmtree``
   删干净 —— 共享仓库不留痕（这条产物目录本身就是下载白名单的一部分，
   留垃圾会被当成真实用户产物扫出来）。
2. **锁契约，不锁文件名。** 断言的是「PDF 必须被选为主报告且排在首位」
   「``path`` 必须是相对项目根的 posix 路径」这类前端依赖的不变式，
   而不是某次运行的具体清单。
3. **PDF 能力按环境判定。** ``weasyprint`` 可能没装（CI / 别的机器），
   所以引擎缺失时只断言「优雅降级」而不是「必须生成 PDF」。

用法::

    python tests/test_artifacts.py        # 全量
    python tests/test_artifacts.py -v     # 打印每条断言明细

环境变量::

    CC_PY_BIN   跑 ``finalize_report`` / ``cc_report`` 的解释器
                （默认取 ``/root/anaconda3/envs/shiyu/bin/python``，
                不存在则回落 ``sys.executable``）—— 因为它们依赖
                langchain_core / markdown2，而本脚本自身只用标准库。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import paths as P                      # noqa: E402
from core import pdf as PDF                      # noqa: E402
from core.artifacts import (                     # noqa: E402
    _artifact_kind,
    _primary_index,
    build_attachments_directive,
    build_workspace_directive,
    collect_artifacts,
    parse_tool_output,
    resolve_tool_output_path,
)

RESULTS: List[Tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str = "") -> None:
    RESULTS.append((bool(ok), name, detail))


def _py_bin() -> str:
    cand = os.environ.get("CC_PY_BIN") or "/root/anaconda3/envs/shiyu/bin/python"
    return cand if os.path.exists(cand) else sys.executable


def _run_py(code: str, *, cwd: Path = ROOT, timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(
        [_py_bin(), "-c", code], cwd=str(cwd),
        capture_output=True, text=True, timeout=timeout,
    )


class _Sandbox:
    """临时会话目录：``log/output/{tid}/``，退出时删除。"""

    def __init__(self) -> None:
        self.tid = f"_test_artifacts_{uuid.uuid4().hex[:8]}"
        self.dir = ROOT / "log" / "output" / self.tid

    def __enter__(self) -> Path:
        self.dir.mkdir(parents=True, exist_ok=True)
        return self.dir

    def __exit__(self, *exc: object) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)


# ---------------------------------------------------------------- 类型映射
def test_kind_map() -> None:
    expected = {
        ".pdf": "report", ".md": "md", ".html": "html", ".htm": "file",
        ".png": "image", ".jpg": "image", ".jpeg": "image",
        ".csv": "data", ".xlsx": "data", ".log": "log",
        ".txt": "log", ".json": "data", ".zip": "file",
    }
    for ext, kind in expected.items():
        check(_artifact_kind(ext) == kind, f"{ext} → {kind}", _artifact_kind(ext))
    # 未知后缀不能抛异常，必须归到 file（前端只按 kind 选图标）
    check(_artifact_kind(".weird") == "file", "未知后缀 → file", _artifact_kind(".weird"))
    # kind 表里的每个后缀都应该能下载，否则前端会为「永远 404 的文件」渲染图标
    unreachable = sorted(set(P._ARTIFACT_KINDS) - set(P.DOWNLOAD_ALLOWED_EXTS))
    check(not unreachable, "kind 表的后缀都在下载白名单内", str(unreachable))


def test_whitelist() -> None:
    for ext in (".pdf", ".md", ".html", ".csv", ".png", ".docx"):
        check(ext in P.DOWNLOAD_ALLOWED_EXTS, f"下载白名单含 {ext}")
    try:
        from core.attachments import ALLOWED_UPLOAD_EXTS as UP
    except Exception as exc:                      # noqa: BLE001
        check(False, "core.attachments 可导入", f"{type(exc).__name__}: {exc}")
        return
    missing = sorted(set(UP) - set(P.DOWNLOAD_ALLOWED_EXTS))
    # 上传得进去却下不出来，是最容易漏的一类不一致
    check(not missing, "上传白名单 ⊆ 下载白名单", f"缺 {missing}")

    check(P.SKILL_REPORT_DIR in P.DOWNLOAD_ROOTS, "技能产物目录在下载白名单内",
          str(P.SKILL_REPORT_DIR))
    check(P.SKILL_REPORT_DIR.is_dir(), "技能产物目录已创建（启动即 mkdir）")
    for ext in P.DOWNLOAD_ALLOWED_EXTS:
        check(ext in P.DOWNLOAD_MIME_TYPES, f"MIME 表覆盖 {ext}")


# ---------------------------------------------------------------- 主报告选举
def test_primary_index() -> None:
    items = [{"kind": "csv"}, {"kind": "md"}, {"kind": "report"}]
    check(_primary_index(items) == 2, "PDF(report) 优先于 md", str(_primary_index(items)))
    check(_primary_index([{"kind": "csv"}, {"kind": "md"}]) == 1, "无 report 时选 md")
    check(_primary_index([{"kind": "csv"}, {"kind": "log"}]) is None,
          "无报告类产物时不选举主报告")


# ---------------------------------------------------------------- PDF 引擎
def test_pdf_engine() -> None:
    engine = PDF.pdf_engine_path()
    # 返回值是路径字符串（可能与 shutil.which 结果一致），不是 Path
    check(isinstance(engine, str) and Path(engine).is_file() and os.access(engine, os.X_OK),
          "pdf_engine_path 只返回可执行文件路径", str(engine))
    check(PDF.is_available() == (engine is not None), "is_available 与引擎探测一致",
          f"engine={engine} available={PDF.is_available()}")
    check(isinstance(PDF.engine_name(), str) and PDF.engine_name(), "engine_name 非空",
          PDF.engine_name())


def test_pdf_render() -> None:
    with _Sandbox() as d:
        src = d / "r.html"
        src.write_text("<!DOCTYPE html><html><head><meta charset='utf-8'>"
                       "<title>报告</title></head><body><h1>测试报告</h1></body></html>",
                       encoding="utf-8")
        out = PDF.html_to_pdf(src)
        if not PDF.is_available():
            check(out is None, "引擎缺失时 html_to_pdf 返回 None（不抛异常）", str(out))
        else:
            ok = out is not None and out.exists() and out.stat().st_size > 800
            check(ok, "html_to_pdf 产出 PDF 文件",
                  f"{out} size={out.stat().st_size if out and out.exists() else 0}")
            if ok:
                with out.open("rb") as fh:
                    check(fh.read(5) == b"%PDF-", "产物是合法 PDF 头")

        missing = PDF.html_to_pdf(d / "not_exists.html")
        check(missing is None, "源文件不存在时返回 None（不抛异常）", str(missing))

        # 没有 weasyprint 时 pandoc 也可能不在 → 两条路都断时必须返回 None
        if PDF.is_available():
            md = d / "r.md"
            md.write_text("# 标题\n\n| a | b |\n| - | - |\n| 1 | 2 |\n",
                          encoding="utf-8")
            mout = PDF.md_to_pdf(md)
            check(mout is not None and mout.exists() and mout.stat().st_size > 800,
                  "md_to_pdf 产出 PDF 文件",
                  f"{mout} size={mout.stat().st_size if mout and mout.exists() else 0}")
            check(mout is not None and not (d / "r.src.html").exists(),
                  "md_to_pdf 清理中间 HTML")


# ---------------------------------------------------------------- 产物收集
def test_collect_basic() -> None:
    with _Sandbox() as d:
        t0 = time.time()
        (d / "report.md").write_text("# hi", encoding="utf-8")
        (d / "report.html").write_text("<h1>hi</h1>", encoding="utf-8")
        (d / "report.pdf").write_bytes(b"%PDF-1.4 fake")
        (d / "chart.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        (d / ".hidden.md").write_text("x", encoding="utf-8")
        (d / "evil.exe").write_bytes(b"MZ")
        # 固定 mtime，避免同一秒内排序不稳
        base = int(time.time())
        for i, n in enumerate(("report.md", "report.html", "report.pdf", "chart.png")):
            os.utime(d / n, (base - 10 + i, base - 10 + i))

        items = collect_artifacts(d.name, "http://h:8020", t0 - 60)
        names = [i["name"] for i in items]
        check(names == ["report.pdf", "report.md", "report.html", "chart.png"],
              "PDF 置顶 + 其余按 mtime 升序", str(names))
        check(items[0]["is_primary"] is True, "PDF 被标记为主报告")
        check(sum(1 for i in items if i["is_primary"]) == 1, "主报告唯一",
              str([i["name"] for i in items if i["is_primary"]]))
        check(".hidden.md" not in names, "隐藏文件被过滤")
        check("evil.exe" not in names, "白名单外后缀被过滤")

        it = items[0]
        check(it["path"] == f"log/output/{d.name}/report.pdf",
              "path 是相对项目根的 posix 路径", it["path"])
        check(it["url"] == f"http://h:8020/download?filename=log/output/{d.name}/report.pdf",
              "url 指向 /download 且已转义", it["url"])
        check(it["inline_url"] == it["url"] + "&inline=1", "inline_url 追加 inline=1")
        check(it["ext"] == "pdf" and it["kind"] == "report" and it["size"] == 13,
              "ext/kind/size 填充正确", f"{it['ext']}/{it['kind']}/{it['size']}")
        check(set(it) == {"name", "ext", "kind", "size", "mtime", "path", "url",
                          "inline_url", "is_primary"},
              "字段集合与契约一致（前端按此渲染）", str(sorted(it)))


def test_collect_time_window() -> None:
    with _Sandbox() as d:
        old = d / "old.md"
        old.write_text("x", encoding="utf-8")
        stale = time.time() - 3600
        os.utime(old, (stale, stale))
        new = d / "new.md"
        new.write_text("y", encoding="utf-8")

        names = [i["name"] for i in collect_artifacts(d.name, "http://h", time.time() - 60)]
        check(names == ["new.md"], "时间窗外的旧文件不入选", str(names))
        names = [i["name"] for i in collect_artifacts(d.name, "http://h", stale - 60)]
        check(sorted(names) == ["new.md", "old.md"], "放宽窗口后旧文件入选", str(names))


def test_collect_truncate() -> None:
    with _Sandbox() as d:
        # 时间窗是「t_start 之后」的硬门槛：要造「最旧但仍在窗口内」的样本，
        # 只能把 t_start 整体往前挪，不能把文件 mtime 往前推。
        t0 = time.time() - 1000
        base = int(time.time()) - 900
        for i in range(6):
            f = d / f"{i}.csv"
            f.write_text("a,b", encoding="utf-8")
            os.utime(f, (base + i, base + i))
        (d / "z.pdf").write_bytes(b"%PDF-1.4")
        os.utime(d / "z.pdf", (base - 10, base - 10))   # 最旧 → 排序第一

        items = collect_artifacts(d.name, "http://h", t0, max_items=3)
        check(len(items) == 3 and items[0]["name"] == "z.pdf",
              "截断保留最旧样本", str([i["name"] for i in items]))
        check(len(items) == 3, "max_items 生效", str(len(items)))
        check(any(i["is_primary"] for i in items),
              "截断后仍能选出主报告（先截断再选举）",
              str([i["name"] for i in items]))


def test_collect_tool_paths() -> None:
    """工具输出里捕获的路径要能跨目录入选（技能把产物写到 tmp/skills_report）。"""
    d = P.SKILL_REPORT_DIR
    f = d / f"_test_{uuid.uuid4().hex[:8]}.md"
    f.write_text("# 技能报告", encoding="utf-8")
    try:
        items = collect_artifacts("_no_such_thread", "http://h", time.time(), [f])
        check([i["name"] for i in items] == [f.name],
              "tool_paths 直传的产物入选", str([i["name"] for i in items]))
        check(items[0]["path"] == f"tmp/skills_report/{f.name}",
              "跨目录产物 path 仍相对项目根", items[0]["path"])
    finally:
        f.unlink(missing_ok=True)

    outside = Path("/tmp") / f"_outside_{uuid.uuid4().hex[:8]}.md"
    outside.write_text("x", encoding="utf-8")
    try:
        items = collect_artifacts("_no_such_thread", "http://h", time.time(), [outside])
        check(items == [], "白名单目录之外的文件不会入选", str([i["name"] for i in items]))
    finally:
        outside.unlink(missing_ok=True)


def test_no_primary() -> None:
    with _Sandbox() as d:
        (d / "data.csv").write_text("a,b", encoding="utf-8")
        items = collect_artifacts(d.name, "http://h", time.time() - 60)
        check(len(items) == 1, "数据文件仍会入选", str(items))
        check(all(i["is_primary"] is False for i in items),
              "只有数据文件时不标记主报告", str(items))


# ---------------------------------------------------------------- 工具契约
def test_tool_output_contract() -> None:
    payload = {"result": True, "md": "/log/output/t/r.md",
               "html": "/log/output/t/r.html", "pdf": "/log/output/t/r.pdf"}
    check(resolve_tool_output_path(None) is None, "缺字段时返回 None（不抛异常）")
    for key in ("md", "html", "pdf"):
        p = resolve_tool_output_path(payload[key])
        check(p is not None and p.name == f"r.{key}",
              f"虚拟路径 {key} 可解析", str(p))
    check(resolve_tool_output_path("") is None, "空串返回 None")
    check(isinstance(parse_tool_output(json.dumps(payload)), dict),
          "JSON 契约可解析为 dict")


def test_scan_tool_output_keys() -> None:
    """``_scan_tool_output`` 必须认得三套字段名，否则另一批工具产物静默丢失。"""
    code = r'''
import json, sys
sys.path.insert(0, ".")
from routes.chat_routes import _scan_tool_output
out = {}
for label, payload in {
    "finalize_report": {"result": True, "md": "/log/output/t/r.md",
                        "html": "/log/output/t/r.html", "pdf": "/log/output/t/r.pdf"},
    "cc_report": {"markdown": "/log/output/t/r.md"},
    "legacy": {"final_md": "/log/output/t/r.md"},
}.items():
    paths = []
    _scan_tool_output("finalize_report", json.dumps(payload), paths)
    out[label] = sorted(p.name for p in paths)
print("__JSON__" + json.dumps(out))
'''
    r = _run_py(code)
    ok = r.returncode == 0
    check(ok, "routes.chat_routes 可在独立进程导入", (r.stderr or "")[-300:])
    if not ok:
        return
    line = [ln for ln in r.stdout.splitlines() if ln.startswith("__JSON__")]
    check(bool(line), "扫描结果可回读", r.stdout[-200:])
    if not line:
        return
    got = json.loads(line[0][len("__JSON__"):])
    check(got["finalize_report"] == ["r.html", "r.md", "r.pdf"],
          "finalize_report 的 md/html/pdf 全部捕获", str(got["finalize_report"]))
    check(got["cc_report"] == ["r.md"], "cc_report 的 markdown 字段被捕获",
          str(got["cc_report"]))
    check(got["legacy"] == ["r.md"], "旧字段 final_md 仍被捕获", str(got["legacy"]))


def test_finalize_report_tool() -> None:
    """端到端：md → (md, html, pdf) 三件套 + 契约 JSON。"""
    with _Sandbox() as d:
        md = d / "r.md"
        md.write_text("# 压射位置分析\n\n结论：正常。\n", encoding="utf-8")
        code = (
            "import json, sys\n"
            "sys.path.insert(0, '.')\n"
            "from tools.server_tools import finalize_report\n"
            f"out = finalize_report.invoke({{'md_path': '/log/output/{d.name}/r.md',"
            " 'title': '压射位置分析报告'})\n"
            "print('__JSON__' + json.dumps(out, ensure_ascii=False))\n"
        )
        r = _run_py(code)
        ok = r.returncode == 0
        check(ok, "tools.server_tools 可导入且 finalize_report 执行成功",
              (r.stderr or "")[-400:])
        if not ok:
            return
        line = [ln for ln in r.stdout.splitlines() if ln.startswith("__JSON__")]
        check(bool(line), "finalize_report 输出可回读", r.stdout[-200:])
        if not line:
            return
        out = json.loads(line[0][len("__JSON__"):])
        if isinstance(out, str):          # 工具返回的是 JSON 字符串，会被二次编码
            out = json.loads(out)
        check(isinstance(out, dict), "契约可解析为 dict", type(out).__name__)
        if not isinstance(out, dict):
            return
        check(out.get("result") is True, "result=true", str(out)[:200])
        check(d.joinpath("r.html").exists(), "生成 HTML 副本")
        html_text = d.joinpath("r.html").read_text(encoding="utf-8") \
            if d.joinpath("r.html").exists() else ""
        check("压射位置分析报告" in html_text, "HTML 标题写入文件名/标题")
        check("Noto Sans CJK" in html_text, "HTML 使用 CJK 字体栈")
        if PDF.is_available():
            check((out.get("pdf") or "").endswith("r.pdf"),
                  "契约里带 pdf 键", str(out.get("pdf")))
            check(d.joinpath("r.pdf").exists() and d.joinpath("r.pdf").stat().st_size > 800,
                  "PDF 落盘",
                  str(d.joinpath("r.pdf").stat().st_size
                      if d.joinpath("r.pdf").exists() else 0))
        else:
            check("pdf" not in out, "引擎缺失时契约不带 pdf 键（前端不该渲染必失败按钮）",
                  str(out.get("pdf")))


def test_cc_report_finalize() -> None:
    """技能库的 ``cc_report.finalize`` 双键返回（markdown + md）。"""
    code = (
        "import json, sys, tempfile, pathlib\n"
        "sys.path.insert(0, 'skills/_shared')\n"
        "import cc_report\n"
        "d = pathlib.Path(tempfile.mkdtemp())\n"
        "p = d / 's.md'\n"
        "p.write_text('# 技能报告\\n\\n正文\\n', encoding='utf-8')\n"
        "out = cc_report.finalize(p)\n"
        "print('__JSON__' + json.dumps({'keys': sorted(out),"
        " 'same': out.get('md') == out.get('markdown'),"
        " 'engine': out.get('pdf_engine')}, ensure_ascii=False))\n"
    )
    r = _run_py(code)
    ok = r.returncode == 0
    check(ok, "cc_report 可导入且 finalize 成功", (r.stderr or "")[-400:])
    if not ok:
        return
    line = [ln for ln in r.stdout.splitlines() if ln.startswith("__JSON__")]
    check(bool(line), "cc_report 输出可回读", r.stdout[-200:])
    if not line:
        return
    got = json.loads(line[0][len("__JSON__"):])
    check({"md", "markdown", "pdf", "pdf_engine"} <= set(got["keys"]),
          "cc_report 返回 markdown/md/pdf/pdf_engine 四键", str(got["keys"]))
    check(got["same"] is True, "markdown 与 md 同值（两套字段名兼容）")


def test_directive() -> None:
    text = build_workspace_directive("abc")
    check("log/output/abc/" in text, "指令里写到会话产物目录")
    check("/download?filename=" in text, "指令里包含相对下载链接范式")
    check("禁止写 http://" in text, "指令里禁止绝对地址")
    check("finalize_report" in text, "指令要求调用 finalize_report 登记报告")

    att_text = build_attachments_directive(
        [{"name": "良率.xlsx", "size": 1024,
          "path": "data/uploads/abc/良率.xlsx",
          "vpath": "/data/uploads/abc/良率.xlsx"}],
        "abc",
    )
    check("ATTACHMENT-FIRST" in att_text, "附件指令包含附件优先标记")
    check("不要先调用" in att_text, "附件指令禁止先跑时序技能/子 Agent")
    check("attachment_read" in att_text, "附件指令说明 attachment_read")
    check("不要编造" in att_text, "附件指令要求不要编造缺口/数据")
    check("附件 N" in att_text, "附件指令要求引用附件编号")
    check("data/uploads/abc/良率.xlsx" in att_text, "附件指令包含相对路径")
    check("/data/uploads/abc/良率.xlsx" in att_text, "附件指令包含虚拟路径")


def main(argv: List[str]) -> int:
    verbose = "-v" in argv or "--verbose" in argv
    tests = [
        test_kind_map, test_whitelist, test_primary_index,
        test_pdf_engine, test_pdf_render,
        test_collect_basic, test_collect_time_window, test_collect_truncate,
        test_collect_tool_paths, test_no_primary,
        test_tool_output_contract, test_scan_tool_output_keys,
        test_finalize_report_tool, test_cc_report_finalize, test_directive,
    ]
    print(f"解释器: {_py_bin()}")
    for fn in tests:
        before = len(RESULTS)
        try:
            fn()
        except Exception as exc:              # noqa: BLE001
            check(False, f"{fn.__name__} 未抛异常", f"{type(exc).__name__}: {exc}")
        for ok, name, detail in RESULTS[before:]:
            if ok and not verbose:
                continue
            mark = "✓" if ok else "✗"
            print(f"  {mark} {name}" + (f"  [{detail}]" if detail and not ok else ""))

    failed = [r for r in RESULTS if not r[0]]
    print(f"\n断言 {len(RESULTS)} 条 | 通过 {len(RESULTS) - len(failed)} | 失败 {len(failed)}")
    if failed:
        print("\n失败明细：")
        for _, name, detail in failed:
            print(f"  ✗ {name}  [{detail}]")
        return 1
    print("总判定：通过 ✓")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
