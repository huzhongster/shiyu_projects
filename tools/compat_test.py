#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""tools/compat_test.py —— 2.3 兼容性测试实测脚本。

覆盖：
1. 前端生产构建 + 前端单元测试（node:test）；
2. 浏览器矩阵：Chromium 131 / Chrome for Testing 148 × 两个 PC 分辨率
   （1920×1080、1366×768）× 全部 34 个页面；检查关键选择器可见、无横向
   溢出、无控制台/页面错误、无未预期 4xx/5xx 接口错误（501/502/503 能力未交付单列）；
   并保存关键页面截图；
3. 数据库双栈：方言/双栈纪律/离线中转/回滚守卫 pytest 套件 + GaussDB 兼容工具
   自检 / --dry-run / 迁移 DDL dry-run（GaussDB 活体连通性单独探测）；
4. 目标 OS / ARM64 交付物：当前 OS 信息、ARM64 离线包校验和、镜像架构与
   QEMU aarch64 执行探测（若 Docker 可用）。

用法：
    /root/anaconda3/envs/shiyu/bin/python tools/compat_test.py \
        --out docs/准入测试/证据/2.3_兼容性测试_结果.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BACKEND = os.environ.get("JAC_TEST_BASE", "http://127.0.0.1:8012")
STATIC_PORT = 18088
SHOT_DIR = ROOT / "docs" / "准入测试" / "证据" / "2.3_screenshots"
CHROME_131 = Path("/root/.cache/ms-playwright/chromium-1148/chrome-linux/chrome")
VIEWPORTS = [(1920, 1080), (1366, 768)]
SHOT_PAGES = {"overview", "spc-chart", "supplier-baolong", "maintenance-workshop", "qa"}
PYTHON = "/root/anaconda3/envs/shiyu/bin/python"


def run(cmd: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None, timeout: int = 300) -> dict[str, Any]:
    t0 = time.perf_counter()
    p = subprocess.run(
        cmd, cwd=str(cwd or ROOT), env={**os.environ, **(env or {})},
        text=True, capture_output=True, timeout=timeout,
    )
    return {
        "cmd": " ".join(cmd), "exit": p.returncode,
        "elapsed_s": round(time.perf_counter() - t0, 2),
        "stdout": p.stdout or "", "stderr": p.stderr or "",
        "stdout_tail": (p.stdout or "")[-2500:], "stderr_tail": (p.stderr or "")[-1500:],
    }


def build_frontend(out_dir: Path) -> dict[str, Any]:
    web = ROOT / "fronted" / "jac_poc_web"
    vite = web / "node_modules" / "vite" / "bin" / "vite.js"
    r = run(
        ["node", str(vite), "build", "--outDir", str(out_dir), "--emptyOutDir"],
        cwd=web, env={"VITE_API_BASE": BACKEND}, timeout=180,
    )
    r["dist_index"] = (out_dir / "index.html").is_file()
    r["dist_files"] = len(list(out_dir.rglob("*"))) if out_dir.exists() else 0
    return r


def serve_static(dist_dir: Path, port: int) -> subprocess.Popen:
    proc = subprocess.Popen(
        ["python3", "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(dist_dir)],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    for _ in range(80):
        time.sleep(0.1)
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/index.html", timeout=2) as r:
                if r.status == 200:
                    return proc
        except Exception:  # noqa: BLE001
            pass
    proc.kill()
    raise RuntimeError(f"静态服务器启动失败（:{port}）")


def browser_matrix(static_base: str, token: str) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright  # noqa: PLC0415
    from tools.benchmark_page_time import PAGES  # noqa: PLC0415

    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    browsers_spec: list[dict[str, Any]] = [
        {"name": "chrome-for-testing-148", "executable_path": None},
    ]
    if CHROME_131.is_file():
        browsers_spec.append({"name": "chromium-131", "executable_path": str(CHROME_131)})

    report: dict[str, Any] = {"browsers": [], "pages_total": len(PAGES), "matrix": []}
    with sync_playwright() as pw:
        for spec in browsers_spec:
            launch_kwargs: dict[str, Any] = {"headless": True, "args": ["--no-sandbox"]}
            if spec["executable_path"]:
                launch_kwargs["executable_path"] = spec["executable_path"]
            browser = pw.chromium.launch(**launch_kwargs)
            binfo = {
                "name": spec["name"],
                "version": browser.version,
                "executable_path": spec["executable_path"] or getattr(pw.chromium, "executable_path", ""),
            }
            report["browsers"].append(binfo)
            for width, height in VIEWPORTS:
                ctx = browser.new_context(viewport={"width": width, "height": height})
                ctx.add_init_script(
                    "try { localStorage.setItem('jac_auth_token', '"
                    + token.replace("'", "\\'")
                    + "'); } catch (e) {}"
                )
                cell = {
                    "browser": spec["name"], "version": browser.version,
                    "viewport": f"{width}x{height}",
                    "pages": [], "pass": 0, "fail": 0,
                    "console_errors": 0, "page_errors": 0, "unexpected_http_errors": 0,
                    "overflow_pages": [], "expected_phase_pages": [],
                }
                for pname, route, selector, _is_key in PAGES:
                    pg = ctx.new_page()
                    console_errors: list[str] = []
                    page_errors: list[str] = []
                    http_errors: list[str] = []
                    expected_phase: list[str] = []

                    def on_console(msg: Any) -> None:
                        if msg.type != "error":
                            return
                        txt = str(msg.text or "")[:300]
                        try:
                            loc_url = str((msg.location or {}).get("url") or "")
                        except Exception:  # noqa: BLE001
                            loc_url = ""
                        if "favicon" in txt or "favicon" in loc_url:
                            return
                        if any(x in txt for x in ("501", "502", "503", "NOT_IMPLEMENTED")):
                            expected_phase.append(txt)
                        else:
                            console_errors.append(txt)

                    def on_pageerror(err: Any) -> None:
                        txt = str(err)[:300]
                        if any(x in txt for x in ("501", "502", "503", "NOT_IMPLEMENTED")):
                            expected_phase.append(txt)
                        else:
                            page_errors.append(txt)

                    def on_response(resp: Any) -> None:
                        if "/api/" not in resp.url:
                            return
                        if resp.status >= 500 or resp.status in (400, 401, 403, 404):
                            if resp.status in (501, 502, 503):
                                expected_phase.append(f"HTTP {resp.status} {resp.url}")
                            elif resp.status == 401:
                                http_errors.append(f"HTTP 401 {resp.url}")
                            else:
                                http_errors.append(f"HTTP {resp.status} {resp.url}")

                    pg.on("console", on_console)
                    pg.on("pageerror", on_pageerror)
                    pg.on("response", on_response)
                    url = f"{static_base}/?t={int(time.time()*1000)}#{route}"
                    t0 = time.perf_counter()
                    missing: list[str] = []
                    try:
                        pg.goto(url, wait_until="domcontentloaded", timeout=20000)
                        try:
                            pg.wait_for_selector(selector, state="attached", timeout=12000)
                        except Exception:  # noqa: BLE001
                            missing.append(f"selector {selector} 未出现")
                        pg.wait_for_timeout(350)
                        dom = pg.evaluate(
                            """(sel) => {
                              const el = document.querySelector(sel);
                              const r = el ? el.getBoundingClientRect() : null;
                              const cs = [...document.querySelectorAll('canvas')];
                              return {
                                visible: !!(el && r && r.width > 0 && r.height > 0),
                                overflow_px: Math.max(0, document.documentElement.scrollWidth - window.innerWidth),
                                scroll_width: document.documentElement.scrollWidth,
                                inner_width: window.innerWidth,
                                body_text_len: (document.body.innerText || '').length,
                                canvas_count: cs.length,
                                blank_canvases: cs.filter(c => c.width < 2 || c.height < 2).length,
                                route: location.hash,
                                title: document.title,
                              };
                            }""",
                            selector,
                        )
                        if not dom["visible"]:
                            missing.append(f"selector {selector} 不可见")
                        if dom["overflow_px"] > 2:
                            missing.append(f"横向溢出 {dom['overflow_px']}px")
                        if dom["blank_canvases"] > 0:
                            missing.append(f"{dom['blank_canvases']} 个 canvas 尺寸为 0")
                        shot = ""
                        if spec["name"] == "chrome-for-testing-148" and pname in SHOT_PAGES:
                            sp = SHOT_DIR / f"{width}_{pname}.png"
                            pg.screenshot(path=str(sp), full_page=False)
                            shot = str(sp.relative_to(ROOT))
                        ok = not missing and not console_errors and not page_errors and not http_errors
                        rec = {
                            "name": pname, "route": route, "ok": ok,
                            "selector": selector, "selector_visible": dom["visible"],
                            "overflow_px": dom["overflow_px"], "canvas_count": dom["canvas_count"],
                            "blank_canvases": dom["blank_canvases"], "body_text_len": dom["body_text_len"],
                            "missing": missing, "console_errors": console_errors[:3],
                            "page_errors": page_errors[:3], "http_errors": http_errors[:3],
                            "expected_phase": expected_phase[:3],
                            "shot": shot,
                            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
                        }
                    except Exception as e:  # noqa: BLE001
                        rec = {"name": pname, "route": route, "ok": False, "selector": selector,
                               "missing": [f"{type(e).__name__}: {str(e)[:200]}"],
                               "console_errors": [], "page_errors": [], "http_errors": [],
                               "expected_phase": expected_phase[:3], "shot": "",
                               "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1)}
                    finally:
                        try:
                            pg.close()
                        except Exception:  # noqa: BLE001
                            pass

                    cell["pages"].append(rec)
                    if rec["ok"]:
                        cell["pass"] += 1
                    else:
                        cell["fail"] += 1
                    cell["console_errors"] += len(rec.get("console_errors", []))
                    cell["page_errors"] += len(rec.get("page_errors", []))
                    cell["unexpected_http_errors"] += len(rec.get("http_errors", []))
                    if rec.get("overflow_px", 0) > 2:
                        cell["overflow_pages"].append(pname)
                    if rec.get("expected_phase"):
                        cell["expected_phase_pages"].append(pname)
                cell["ok"] = cell["fail"] == 0
                report["matrix"].append(cell)
                print(
                    f"  {cell['browser']} @ {cell['viewport']}: pass={cell['pass']}/{report['pages_total']} "
                    f"fail={cell['fail']} console={cell['console_errors']} http={cell['unexpected_http_errors']} "
                    f"overflow={cell['overflow_pages']}", flush=True,
                )
                ctx.close()
            browser.close()

        # 旧 e2e 缺陷 D-07-01 单页复核：maintenance-workshop-area 的 .pdm-density canvas
        legacy = {"page": "maintenance-workshop-area", "route": "/#/maintenance/workshop?area=面漆喷房排风"}
        try:
            b2 = pw.chromium.launch(headless=True, args=["--no-sandbox"])
            c2 = b2.new_context(viewport={"width": 1366, "height": 768})
            c2.add_init_script(
                "try { localStorage.setItem('jac_auth_token', '"
                + token.replace("'", "\\'")
                + "'); } catch (e) {}"
            )
            pg2 = c2.new_page()
            from urllib.parse import quote as _quote  # noqa: PLC0415
            pg2.goto(f"{static_base}/?t={int(time.time()*1000)}#/maintenance/workshop?area={_quote('面漆喷房排风')}",
                     wait_until="domcontentloaded", timeout=20000)
            pg2.wait_for_selector(".pdm-risk-table tbody tr", timeout=15000)
            pg2.wait_for_timeout(600)
            before = pg2.locator(".pdm-density canvas").count()
            links = pg2.locator(".pdm-view-tools .pdm-link")
            clicked = False
            if links.count():
                try:
                    links.first.click(timeout=2000)
                    clicked = True
                except Exception:  # noqa: BLE001
                    pass
            pg2.wait_for_timeout(800)
            legacy.update({
                "ok": pg2.locator(".pdm-density canvas").count() >= 1,
                "density_canvas_before": before,
                "density_canvas_after": pg2.locator(".pdm-density canvas").count(),
                "active_matrix_cells": pg2.locator(".pdm-matrix-cell.active").count(),
                "risk_rows": pg2.locator(".pdm-risk-table tbody tr").count(),
                "clicked_expand": clicked,
            })
            c2.close(); b2.close()
        except Exception as e:  # noqa: BLE001
            legacy.update({"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"})
        report["legacy_e2e_workshop_area"] = legacy
    return report


def db_compat_checks() -> dict[str, Any]:
    out: dict[str, Any] = {}
    tests = [
        "tests/test_db_dialect.py", "tests/test_compat_dual.py",
        "tests/test_migrate_dump_load.py", "tests/test_load_dump_standalone.py",
        "tests/test_sql_no_revert.py",
    ]
    r = run([PYTHON, "-m", "pytest", *tests, "-q", "-o", "addopts="], timeout=180)
    m = re.search(r"(\d+)\s+passed", r["stdout_tail"])
    r["passed"] = int(m.group(1)) if m else 0
    out["pytest"] = r
    # 每文件用例数
    per_file = {}
    for t in tests:
        c = run([PYTHON, "-m", "pytest", t, "--collect-only", "-q", "-o", "addopts="], timeout=60)
        per_file[t] = len(re.findall(r"::", c["stdout"]))
    out["test_counts"] = per_file
    for key, cmd in [
        ("compat_selftest", [PYTHON, "tools/gaussdb_sql_compat.py", "--selftest"]),
        ("compat_dry_run", [PYTHON, "tools/gaussdb_sql_compat.py", "--dry-run"]),
        ("migrate_ddl_dry_run", [PYTHON, "tools/migrate_to_gaussdb.py", "--ddl", "--dry-run"]),
    ]:
        out[key] = run(cmd, timeout=120)
    # GaussDB 目标机连通性
    gauss_host = os.environ.get("JAC_GAUSS_HOST", "10.120.35.2")
    try:
        s = socket.socket(); s.settimeout(1.5)
        s.connect((gauss_host, 8000))
        out["gaussdb_reachable"] = True
        s.close()
    except Exception as e:  # noqa: BLE001
        out["gaussdb_reachable"] = False
        out["gaussdb_error"] = f"{type(e).__name__}: {e}"
    return out


def env_checks() -> dict[str, Any]:
    info: dict[str, Any] = {}
    info["uname"] = run(["uname", "-a"], timeout=10)["stdout_tail"].strip()
    try:
        info["os_release"] = Path("/etc/os-release").read_text(encoding="utf-8").strip()
    except Exception:  # noqa: BLE001
        info["os_release"] = ""
    info["python"] = run([PYTHON, "--version"], timeout=10)["stdout_tail"].strip()
    info["node"] = run(["node", "--version"], timeout=10)["stdout_tail"].strip()

    # 前端单测与构建结果由 main 传入；这里检查 ARM64 离线包与镜像
    pkg = ROOT / "out" / "jac-paint-1.0.0-linux-arm64"
    arm: dict[str, Any] = {"package_dir": str(pkg), "package_exists": pkg.is_dir()}
    if pkg.is_dir():
        arm["checksum"] = run(["sha256sum", "-c", "SHA256SUMS"], cwd=pkg, timeout=60)
        arm["manifest"] = (pkg / "MANIFEST.txt").read_text(encoding="utf-8")[:1200] if (pkg / "MANIFEST.txt").is_file() else ""
    di = run(["docker", "image", "inspect", "jac-paint:1.0.0", "--format", "{{.Architecture}} {{.Os}} {{.Created}} {{.Size}}"], timeout=30)
    arm["docker_inspect"] = di
    dr = run(["docker", "run", "--rm", "--platform", "linux/arm64", "jac-paint:1.0.0", "uname", "-m"], timeout=90)
    arm["docker_run_arch"] = dr
    info["arm64"] = arm
    return info


def main() -> int:
    ap = argparse.ArgumentParser(description="2.3 兼容性测试")
    ap.add_argument("--out", default=str(ROOT / "docs" / "准入测试" / "证据" / "2.3_兼容性测试_结果.json"))
    args = ap.parse_args()
    started = datetime.now().isoformat(timespec="seconds")
    from tools._bench_auth import resolve_bench_token  # noqa: PLC0415

    token = resolve_bench_token(BACKEND)
    if not token:
        print("无法获取测试令牌", file=sys.stderr)
        return 2

    report: dict[str, Any] = {
        "started_at": started,
        "tool": "tools/compat_test.py",
        "backend": BACKEND,
        "static_port": STATIC_PORT,
    }
    print("[1/4] 前端构建与单元测试…", flush=True)
    dist = Path("/tmp/jac_compat_dist")
    report["frontend_build"] = build_frontend(dist)
    web = ROOT / "fronted" / "jac_poc_web"
    r = run(["npm", "test"], cwd=web, timeout=120)
    m_tests = re.search(r"# tests (\d+)", r["stdout_tail"])
    m_pass = re.search(r"# pass (\d+)", r["stdout_tail"])
    m_fail = re.search(r"# fail (\d+)", r["stdout_tail"])
    r["tests"] = int(m_tests.group(1)) if m_tests else 0
    r["pass"] = int(m_pass.group(1)) if m_pass else 0
    r["fail"] = int(m_fail.group(1)) if m_fail else 0
    report["frontend_tests"] = r

    print("[2/4] 浏览器矩阵…", flush=True)
    proc = None
    try:
        proc = serve_static(dist, STATIC_PORT)
        report["browser_matrix"] = browser_matrix(f"http://127.0.0.1:{STATIC_PORT}", token)
    finally:
        if proc:
            proc.kill()

    print("[3/4] 数据库双栈兼容测试…", flush=True)
    report["db_compat"] = db_compat_checks()

    print("[4/4] 环境与 ARM64 交付物检查…", flush=True)
    report["environment"] = env_checks()
    report["finished_at"] = datetime.now().isoformat(timespec="seconds")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n已写入: {out}", flush=True)
    bm = report["browser_matrix"]["matrix"]
    print("浏览器矩阵:", [(c["browser"], c["viewport"], f"{c['pass']}/{report['browser_matrix']['pages_total']}") for c in bm])
    print("前端测试:", report["frontend_tests"].get("tests"), "pass", report["frontend_tests"].get("pass"))
    print("双栈 pytest passed:", report["db_compat"]["pytest"].get("passed"), "GaussDB reachable:", report["db_compat"].get("gaussdb_reachable"))
    print("ARM64 arch:", report["environment"]["arm64"].get("docker_run_arch", {}).get("stdout_tail", "").strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
