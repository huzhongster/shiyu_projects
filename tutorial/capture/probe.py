"""页面探针：写截图 spec 之前，先看看页面上到底有哪些按钮和字段。

用法::

    python tutorial/capture/probe.py /wo/WO-01 /bas/BAS-01
    python tutorial/capture/probe.py /inv/INV-01 --json > /tmp/probe.json
    python tutorial/capture/probe.py /rs/RS-10 --role worker

输出每一项都是**界面上真实存在的文案**，spec 里直接照着写选择器就不会错。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import BASE_URL, HIDE_CSS, ROLE_ACCOUNTS  # noqa: E402

PROBE_JS = r"""
() => {
  const txt = (el) => (el ? (el.innerText || '').replace(/\s+/g, ' ').trim() : '');
  const uniq = (arr) => [...new Set(arr.filter(Boolean))];
  // 只关心正文与页头，避免把左侧菜单几百个按钮也算进来
  const inScope = (el) => !!el.closest('main, .cfg-head, header');
  return {
    title: txt(document.querySelector('.cfg-head__left strong, .page-head__title, h1')),
    breadcrumb: txt(document.querySelector('[aria-label="面包屑"], .app-crumb')),
    head: txt(document.querySelector('.cfg-head, .page-head')),
    tabs: uniq([...document.querySelectorAll('[role=tab], .cfg-tabs__item, .app-tabs__item')].map(txt)),
    buttons: uniq([...document.querySelectorAll('button')].filter(inScope)
      .map(txt).filter((t) => t && t.length <= 12)),
    fields: uniq([...document.querySelectorAll('.cfg-field__label, .app-field__label, .el-form-item__label, label')]
      .filter(inScope).map(txt).filter((t) => t && t.length <= 14)).slice(0, 40),
    headers: uniq([...document.querySelectorAll('thead th')].map(txt)),
    rows: document.querySelectorAll('tbody tr').length,
    firstRow: txt(document.querySelector('tbody tr')),
    textSample: txt(document.querySelector('main')).slice(0, 240),
  };
}
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python tutorial/capture/probe.py")
    parser.add_argument("paths", nargs="+", help="站内路径，如 /wo/WO-01")
    parser.add_argument("--role", default="admin", choices=sorted(ROLE_ACCOUNTS))
    parser.add_argument("--json", action="store_true", help="输出 JSON（默认给人看）")
    args = parser.parse_args(argv)

    from playwright.sync_api import sync_playwright

    account = ROLE_ACCOUNTS[args.role]
    results: dict[str, object] = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
        context.add_init_script(
            "(() => { try {"
            f"localStorage.setItem('cfg.demo.account', {json.dumps(account['account'])});"
            f"localStorage.setItem('cfg.demo.password', {json.dumps(account['password'])});"
            "} catch (e) {} })();"
        )
        context.add_init_script(
            f"(() => {{ const s = document.createElement('style');"
            f"s.textContent = {json.dumps(HIDE_CSS)};"
            "document.addEventListener('DOMContentLoaded',"
            " () => document.head.appendChild(s)); })();"
        )
        page = context.new_page()
        page.set_default_timeout(20000)
        for path in args.paths:
            page.goto(f"{BASE_URL}{path}", wait_until="domcontentloaded")
            try:
                page.wait_for_selector("main", timeout=20000)
            except Exception:  # noqa: BLE001
                pass
            page.wait_for_timeout(1200)
            info = page.evaluate(PROBE_JS)
            info["path"] = path
            results[path] = info
            if not args.json:
                print(f"\n=== {path}")
                for key in ("title", "head", "tabs", "buttons", "fields", "headers", "rows", "firstRow"):
                    value = info.get(key)
                    if value:
                        print(f"  {key}: {value}")
        browser.close()
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
