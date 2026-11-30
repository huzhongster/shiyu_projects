#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""只读 UAT 冒烟：关键页面加载、控制台错误、截图。

不发送聊天、不上传、不点击任何写操作按钮；仅切换质量运营的只读页签。
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

PAGES = [
    ("plan", "/production/plan", ".prod-page"),
    ("downtime", "/production/downtime", ".prod-page"),
    ("quality", "/production/quality", ".qa-page"),
    ("realtime", "/realtimedata", ".rtd-page"),
    ("data-foundation", "/dataFoundation/index", ".df-grid"),
    ("inspect", "/inspect/plan", ".ins-page"),
    ("ask", "/ask/index", ".ask"),
]


def _out_dir(base: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = Path(base) / f"uat-{stamp}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:5175")
    parser.add_argument("--out", default="log/qa")
    parser.add_argument("--width", type=int, default=1440)
    parser.add_argument("--height", type=int, default=1000)
    args = parser.parse_args()

    out = _out_dir(args.out)
    results: list[dict] = []
    failures = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for name, route, selector in PAGES:
            page = browser.new_page(viewport={"width": args.width, "height": args.height})
            errors: list[str] = []
            page.on(
                "console",
                lambda message, sink=errors: sink.append(f"{message.type}: {message.text}")
                if message.type == "error" else None,
            )
            page.on("pageerror", lambda exc, sink=errors: sink.append(f"pageerror: {exc}"))
            started = time.perf_counter()
            status = "pass"
            try:
                page.goto(f"{args.base}/?t={int(time.time())}#{route}", wait_until="networkidle", timeout=120000)
                page.wait_for_timeout(2500)
                if not page.locator(selector).count():
                    status = "fail"
                    errors.append(f"缺少页面主容器 {selector}")
                if errors:
                    status = "fail"
            except Exception as exc:  # noqa: BLE001
                status = "fail"
                errors.append(f"{type(exc).__name__}: {exc}")
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            shot = out / f"{name}.png"
            try:
                page.screenshot(path=str(shot), full_page=True)
            except Exception:  # noqa: BLE001
                pass
            results.append(
                {
                    "page": name,
                    "route": route,
                    "status": status,
                    "elapsed_ms": elapsed_ms,
                    "errors": errors[:20],
                    "screenshot": str(shot),
                }
            )
            if status != "pass":
                failures += 1
            page.close()

        # 质量运营四个只读页签：仅切换 tab，不触发表格写操作。
        page = browser.new_page(viewport={"width": args.width, "height": args.height})
        tabs = ["EOL 终检", "拧紧质量", "焊接质量", "涂胶窗口"]
        tab_errors: list[str] = []
        page.on("pageerror", lambda exc: tab_errors.append(str(exc)))
        page.goto(f"{args.base}/#/production/quality", wait_until="networkidle", timeout=120000)
        page.wait_for_timeout(2500)
        for label in tabs:
            try:
                page.get_by_text(label, exact=True).first.click()
                page.wait_for_timeout(1800)
                shot = out / f"quality-{tabs.index(label) + 1}.png"
                page.screenshot(path=str(shot), full_page=True)
                results.append(
                    {
                        "page": f"quality-tab:{label}",
                        "route": "/production/quality",
                        "status": "pass" if not tab_errors else "fail",
                        "errors": tab_errors[:10],
                        "screenshot": str(shot),
                    }
                )
            except Exception as exc:  # noqa: BLE001
                failures += 1
                results.append(
                    {
                        "page": f"quality-tab:{label}",
                        "route": "/production/quality",
                        "status": "fail",
                        "errors": [f"{type(exc).__name__}: {exc}"],
                    }
                )
        page.close()
        browser.close()

    summary = {
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "base": args.base,
        "viewport": [args.width, args.height],
        "pages": results,
        "failures": failures,
    }
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
