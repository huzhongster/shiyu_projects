"""点一下看看：打开某个页面、点某个按钮，把弹层/抽屉里的元素打印出来。

用法：
    python tutorial/capture/_peek.py /wo/WO-05 改派 [--role planner] [--row 0]
"""

from __future__ import annotations

import argparse
import asyncio

from playwright.async_api import async_playwright

CREDS = """
localStorage.setItem('cfg.demo.account', '__ACC__');
localStorage.setItem('cfg.demo.password', '__PWD__');
localStorage.setItem('cfg.demo.tenant', 'F002');
sessionStorage.removeItem('cfg.auth.token');
"""

DUMP = """() => {
  const roots = document.querySelectorAll('[role=dialog], .app-drawer, .app-modal, .cfg-modal, .el-drawer, .el-dialog');
  return [...roots].map(e => {
    const r = e.getBoundingClientRect();
    const texts = [...e.querySelectorAll('button')].map(b => (b.innerText || b.getAttribute('aria-label') || '').trim()).filter(Boolean);
    const labels = [...e.querySelectorAll('label, .app-field__label, .cfg-field__label')].map(l => l.innerText.trim()).filter(Boolean);
    const sw = [...e.querySelectorAll('select')].map(s => 'select:' + [...s.options].slice(0,4).map(o => o.text).join('/'));
    return {cls: e.className, size: Math.round(r.width) + 'x' + Math.round(r.height),
            buttons: texts, labels, selects: sw, text: e.innerText.slice(0, 260).replace(/\\n/g, ' / ')};
  });
}"""

PASSWORDS = {"admin": "Admin@123"}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("button", nargs="?")
    ap.add_argument("--role", default="admin")
    ap.add_argument("--row", type=int, default=0, help="第几个同名按钮（从 0 开始）")
    ap.add_argument("--base", default="http://127.0.0.1:5200")
    args = ap.parse_args()

    creds = (CREDS.replace("__ACC__", args.role)
                  .replace("__PWD__", PASSWORDS.get(args.role, "Aa123456")))

    async with async_playwright() as p:
        b = await p.chromium.launch()
        page = await (await b.new_context(viewport={"width": 1440, "height": 900})).new_page()
        await page.add_init_script(creds)
        await page.goto(args.base + args.path)
        await page.wait_for_timeout(2600)
        if args.button:
            btns = page.get_by_role("button", name=args.button, exact=True)
            n = await btns.count()
            print(f"按钮「{args.button}」共 {n} 个")
            if n:
                idx = min(args.row, n - 1)
                print("点第", idx, "个")
                await btns.nth(idx).click()
                await page.wait_for_timeout(1500)
        found = await page.evaluate(DUMP)
        for item in found:
            print("\n--- 弹层 ---")
            print("class  :", item["cls"])
            print("size   :", item["size"])
            print("buttons:", item["buttons"])
            print("labels :", item["labels"])
            print("selects:", item["selects"])
            print("text   :", item["text"])
        if args.button and not found:
            print("没弹出弹层，url:", page.url)
            print("body:", (await page.evaluate("() => document.body.innerText"))[:700].replace("\n", " / "))
        if not args.button:
            print("url:", page.url)
            print("body:", (await page.evaluate("() => document.body.innerText"))[:700].replace("\n", " / "))
        await b.close()


asyncio.run(main())
