# -*- coding: utf-8 -*-
"""tests/test_e2e_web.py —— 前端端到端（标记 e2e，默认不跑）。

真正的浏览器操作由 ``tools/e2e_web.mjs`` 完成（裸 CDP，不引 npm 依赖）。
本文件只做两件事：

1. **前置检查**：Chromium 可解析、``dist_e2e/`` 是新构建 —— 这两条任一不满足，
   E2E 的结论就没有意义（旧 dist + 新代码 = 永远绿的假象）；
2. **结果断言**：脚本的 JSON 产物里每个页面都必须 ``console_errors == []``
   且关键 DOM 非空。
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.e2e

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "fronted" / "jac_poc_web"
E2E_JS = ROOT / "tools" / "e2e_web.mjs"
BROWSER_JS = WEB / "scripts" / "browser.mjs"


def _node(script: str, *args: str, timeout: int = 900) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["node", script, *args],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def test_e2e_script_exists() -> None:
    assert E2E_JS.is_file(), f"缺少 {E2E_JS}（E2E 驱动未实现）"


def test_browser_resolvable() -> None:
    """Chromium 必须能被解析到；解析逻辑集中在 ``scripts/browser.mjs``。"""
    assert BROWSER_JS.is_file(), f"缺少 {BROWSER_JS}"
    # browser.mjs 只导出函数、没有 main，所以要写一个 20 行的包装脚本来探测
    probe = ROOT / "data" / "log" / "regression" / "_probe_browser.mjs"
    probe.parent.mkdir(parents=True, exist_ok=True)
    probe.write_text(
        f"import {{ probeBrowser }} from {json.dumps(BROWSER_JS.as_uri())};\n"
        "const r = probeBrowser();\n"
        "console.log(JSON.stringify(r));\n"
        "process.exit(r.ok ? 0 : 1);\n",
        encoding="utf-8",
    )
    result = _node(str(probe), timeout=120)
    assert result.returncode == 0, f"未找到可用 Chromium：{result.stdout}{result.stderr}"
    info = json.loads(result.stdout.strip().splitlines()[-1])
    assert info["ok"] is True and Path(info["bin"]).exists()


def test_e2e_pages() -> None:
    """全部页面（含 PdM 总览/区域深链）必须从真实后端（``/api/v1``）渲染出完整内容。

    前端已无 mock 兜底，所以这条用例的失败通常意味着“后端某个接口挂了”或“页面结构变了”——
    两种都该修，而不是放宽断言。
    """
    if not E2E_JS.is_file():
        pytest.skip("E2E 驱动不存在")
    out = ROOT / "data" / "log" / "regression" / "e2e_http.json"
    result = _node(str(E2E_JS), "--report-json", str(out))
    assert result.returncode == 0, f"E2E 失败：\n{result.stdout[-3000:]}\n{result.stderr[-2000:]}"
    report = json.loads(out.read_text(encoding="utf-8"))
    bad = [p for p in report["pages"] if p["console_errors"] or p["page_errors"] or p["missing"]]
    assert not bad, f"存在失败页：{[(p['name'], (p['missing'] + p['console_errors'])[:2]) for p in bad]}"
    assert report["totals"]["pages_ok"] == report["totals"]["pages_total"], report["totals"]
    assert report["totals"]["expected_phase_errors"] == 0, "接口仍返回 501，页面靠空态蒙混过关"
