# -*- coding: utf-8 -*-
"""中英双语 E2E（真实浏览器 / 纯标准库 CDP）。

验证前端双语方案在真实浏览器里的行为：

  1. 首次访问（无 ?lang、无本地记忆）→ 默认中文
  2. 顶栏语言开关切到 EN → 界面与业务数据即时变英文、``<html lang="en">``、选择被记住
  3. 刷新页面（URL 不带 ?lang）→ 仍为英文（持久化生效）
  4. 英文界面下再登录 → 侧边导航 / 页面标题均为英文
  5. 数据值不被翻译：``<option value>`` 仍是后端真实枚举（绿/黄/红）
  6. 英文态逐页检查：页面可见文本不含中文字符，关键业务数据为英文
  7. 运行中切回中文 → 界面与业务数据即时恢复中文，无需刷新
  8. 助手英文建议可点击并返回英文回答
  9. 全局异常：整个过程无未捕获 JS 异常

全程只读（登录 + 语言切换 + 助手问答），不写业务数据。
依赖：被测服务需在运行（通常由 ``run_e2e.py`` 自动拉起）。
退出码：0 全过；1 有失败；2 环境不具备。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cdp_client import CDP, connect, find_chrome, launch, wait_for  # noqa: E402

BASE = os.environ.get("SMOKE_BASE", "http://127.0.0.1:8710")
DEBUG_PORT = int(os.environ.get("CDP_PORT", "9421"))
USER = os.environ.get("I18N_USER", "fan.shuling")          # PM：可登录即可
PASSWD = os.environ.get("I18N_PASS", "Faurecia@2026")

CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")

_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    _results.append((name, bool(ok), detail))
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", name, ("  " + detail) if detail else ""))
    return bool(ok)


def section(title: str) -> None:
    print("\n" + "=" * 68)
    print(title)
    print("=" * 68)


# ---------------------------------------------------------------- 页面脚本
JS_LANG_ATTR = "document.documentElement.lang || ''"

JS_TEXT = """
(function() {
  var el = document.querySelector(%s);
  return el ? (el.textContent || '').trim() : '';
})()
"""

JS_CLICK_TESTID = """
(function() {
  var el = document.querySelector('[data-testid="%s"]');
  if (!el) return false;
  el.click();
  return true;
})()
"""

JS_OPTION_VALUES = """
(function() {
  var sels = document.querySelectorAll('.fx-main select');
  for (var i = 0; i < sels.length; i++) {
    var opts = sels[i].querySelectorAll('option');
    var vals = [];
    for (var j = 0; j < opts.length; j++) vals.push(opts[j].value);
    if (vals.indexOf('绿') >= 0) return vals.join(',');
  }
  return '';
})()
"""

JS_NAV = """
(function() {
  var link = document.querySelector('.fx-sidebar a[href="%s"]');
  if (!link) return false;
  link.click();
  return true;
})()
"""

JS_IS_ZH_HTML = "['zh', 'zh-CN'].indexOf(document.documentElement.lang) >= 0"
JS_TITLE = "document.title || ''"
JS_BODY_TEXT = "document.body.innerText || ''"

JS_SET_INPUT = """
(function() {
  var el = document.querySelector(%s);
  if (!el) return false;
  var setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
  setter.call(el, %s);
  el.dispatchEvent(new Event('input', { bubbles: true }));
  return true;
})()
"""

JS_STORED_LOCALE = "window.localStorage.getItem('appLanguage') || ''"


def text_of(cdp: CDP, selector: str) -> str:
    return cdp.eval(JS_TEXT % json.dumps(selector)) or ""


def click_testid(cdp: CDP, testid: str) -> bool:
    return bool(cdp.eval(JS_CLICK_TESTID % testid))


def do_login(cdp: CDP) -> bool:
    cdp.eval(JS_SET_INPUT % (json.dumps("#fx-user"), json.dumps(USER)))
    cdp.eval(JS_SET_INPUT % (json.dumps("#fx-pass"), json.dumps(PASSWD)))
    click_testid(cdp, "login-submit")
    return wait_for(lambda: cdp.eval("!!document.querySelector('.fx-sidebar')"), timeout=25)


def goto(cdp: CDP, path: str) -> None:
    cdp.eval(JS_NAV % path)
    # 等待加载指示消失，再给后端按语言重新取数留一点时间
    wait_for(lambda: not cdp.eval("!!document.querySelector('.fx-loading')"), timeout=15)
    time.sleep(0.7)


def cjk_snippets(text: str, limit: int = 6) -> list[str]:
    snippets: list[str] = []
    for m in CJK_RE.finditer(text):
        start = max(0, m.start() - 16)
        end = min(len(text), m.end() + 16)
        snippet = text[start:end].replace("\n", " ")
        if snippet not in snippets:
            snippets.append(snippet)
        if len(snippets) >= limit:
            break
    return snippets


def main() -> int:
    chrome = find_chrome()
    if not chrome:
        print("找不到 Chrome/Chromium", file=sys.stderr)
        return 2

    profile = tempfile.mkdtemp(prefix="cdp-i18n-")
    proc = launch(chrome, DEBUG_PORT, profile, size="1600,1050")
    cdp: CDP | None = None
    try:
        cdp = connect(DEBUG_PORT)
        # 刻意不带 ?lang，模拟真实用户首次访问
        cdp.call("Page.navigate", {"url": BASE + "/"})
        wait_for(lambda: cdp.eval("document.readyState === 'complete'"))
        if not wait_for(lambda: cdp.eval("!!document.querySelector('.fx-login-card')"), timeout=25):
            print("登录页未渲染", file=sys.stderr)
            return 2

        # ============================================ 1 默认中文
        section("1. 首次访问默认中文")
        check("html lang 为中文", bool(cdp.eval(JS_IS_ZH_HTML)),
              "lang=%s" % cdp.eval(JS_LANG_ATTR))
        submit_zh = text_of(cdp, '[data-testid="login-submit"]')
        check("登录按钮为中文", submit_zh == "登录", "text=%s" % submit_zh)
        check("未写入本地语言记忆", cdp.eval(JS_STORED_LOCALE) == "",
              "stored=%s" % cdp.eval(JS_STORED_LOCALE))
        check("语言开关存在（两个选项）",
              cdp.eval("document.querySelectorAll('.fx-lang-switch .fx-lang-opt').length") == 2)

        # ============================================ 2 切到英文
        section("2. 切换为英文")
        click_testid(cdp, "lang-en")
        ok = wait_for(lambda: cdp.eval(JS_LANG_ATTR) == "en", timeout=10)
        check("html lang 切换为 en", ok, "lang=%s" % cdp.eval(JS_LANG_ATTR))
        submit_en = text_of(cdp, '[data-testid="login-submit"]')
        check("登录按钮显示英文", submit_en == "Sign in", "text=%s" % submit_en)
        check("中英文案已消失", "登录" not in submit_en)
        stored = cdp.eval(JS_STORED_LOCALE)
        check("语言选择写入 localStorage", stored == "en", "stored=%s" % stored)
        active = text_of(cdp, '.fx-lang-opt.active')
        check("开关高亮在 EN 上", active == "EN", "active=%s" % active)
        doc_title = cdp.eval(JS_TITLE) or ""
        check("浏览器标题英文化且无占位符残留",
              "PMS-APQP" in doc_title and "{{" not in doc_title
              and "Faurecia" not in doc_title,
              "title=%s" % doc_title)

        # ============================================ 3 刷新后仍英文
        section("3. 刷新后语言选择被记住")
        cdp.call("Page.navigate", {"url": BASE + "/"})
        wait_for(lambda: cdp.eval("document.readyState === 'complete'"))
        ok = wait_for(lambda: cdp.eval(JS_LANG_ATTR) == "en", timeout=20)
        check("URL 不带 ?lang 仍为英文", ok, "lang=%s" % cdp.eval(JS_LANG_ATTR))
        check("登录按钮仍为英文", text_of(cdp, '[data-testid="login-submit"]') == "Sign in")

        # ============================================ 4 英文工作台
        section("4. 英文界面下的工作台")
        ok = do_login(cdp)
        if not check("英文界面登录成功", ok):
            return 1
        wait_for(lambda: "Overview" in text_of(cdp, '[data-testid="nav-overview"]'), timeout=15)
        check("侧边导航「项目概览」显示 Overview",
              text_of(cdp, '[data-testid="nav-overview"]').endswith("Overview"),
              "nav=%s" % text_of(cdp, '[data-testid="nav-overview"]'))
        check("侧边导航「PMS 任务清单」显示 PMS Tasks",
              text_of(cdp, '[data-testid="nav-tasks"]').endswith("PMS Tasks"),
              "nav=%s" % text_of(cdp, '[data-testid="nav-tasks"]'))
        title = text_of(cdp, '[data-testid="page-title"]')
        check("页面标题为英文", title == "Project Overview", "title=%s" % title)
        doc_title = cdp.eval(JS_TITLE) or ""
        check("浏览器标题带当前页面名", doc_title.startswith("Project Overview"),
              "title=%s" % doc_title)
        chip = text_of(cdp, '[data-testid="user-chip"]')
        check("顶栏用户名英文化", "Shuling Fan" in chip and not CJK_RE.search(chip),
              "chip=%s" % chip)

        # ============================================ 5 数据值不参与翻译
        section("5. 后端枚举值保持原样")
        goto(cdp, "/tasks")
        wait_for(lambda: cdp.eval(
            "document.querySelectorAll('.fx-main table.fx-table tbody tr').length > 0"),
            timeout=20)
        time.sleep(0.7)
        check("任务页标题为英文",
              text_of(cdp, '[data-testid="page-title"]') == "PMS Task List",
              "title=%s" % text_of(cdp, '[data-testid="page-title"]'))
        values = cdp.eval(JS_OPTION_VALUES) or ""
        check("状态下拉 option value 仍是 绿/黄/红", "绿" in values and "黄" in values,
              "values=%s" % values[:60])
        opt_text = text_of(cdp, '.fx-main select option[value="绿"]')
        check("状态下拉显示文案已英文化", opt_text.endswith("Green"), "option=%s" % opt_text)

        # ============================================ 6 逐页英文且无中文
        section("6. 英文态逐页检查：数据为英文且无中文残留")
        pages = [
            ("/overview", "Seat Frame Welding Line"),
            ("/tasks", "Bid and Nomination Decision"),
            ("/dispatch", "PMS Tasks"),
            ("/gantt", "Gantt"),
            ("/launch", "Master Launch Plan"),
            ("/deliverables", "Customer Contract (Award)"),
            ("/gates", "GR3 · Production Set-up Review"),
            ("/meetings", "Weekly Meeting #38"),
            ("/organization", "Program Manager"),
            ("/alerts", "Commercial milestone overdue"),
            ("/dashboard", "Dashboard"),
            ("/assistant", "Which tasks are red alerts?"),
        ]
        for path, expected in pages:
            goto(cdp, path)
            time.sleep(0.3)
            body = cdp.eval(JS_BODY_TEXT) or ""
            leaks = cjk_snippets(body)
            check("英文页面无中文字符 %s" % path, not leaks,
                  ("leaks=" + " | ".join(leaks)) if leaks else "")
            check("英文页面含英文业务数据 %s" % path, expected in body,
                  "missing=%s" % expected)

        # 助手：点击英文建议，回答与结果表均应为英文
        goto(cdp, "/assistant")
        first_chip = text_of(cdp, ".fx-chip")
        check("助手推荐问题为英文", bool(first_chip) and not CJK_RE.search(first_chip),
              "chip=%s" % first_chip)
        if first_chip:
            cdp.eval("(function(){var el=document.querySelector('.fx-chip'); if(el){el.click(); return true;} return false;})()")
            wait_for(lambda: cdp.eval(
                "document.querySelectorAll('.fx-chat .fx-msg.bot').length >= 2"), timeout=20)
            time.sleep(0.6)
            chat_text = cdp.eval("(document.querySelector('.fx-chat') || {}).innerText || ''") or ""
            leaks = cjk_snippets(chat_text)
            check("助手回答无中文字符", not leaks,
                  ("leaks=" + " | ".join(leaks)) if leaks else "")

        # ============================================ 7 运行中切回中文
        section("7. 运行中切回中文（无需刷新）")
        goto(cdp, "/overview")
        wait_for(lambda: "Seat Frame Welding Line" in (cdp.eval(JS_BODY_TEXT) or ""), timeout=15)
        click_testid(cdp, "lang-zh")
        ok = wait_for(lambda: bool(cdp.eval(JS_IS_ZH_HTML)), timeout=10)
        check("html lang 切回中文", ok, "lang=%s" % cdp.eval(JS_LANG_ATTR))
        ok = wait_for(lambda: "座椅骨架焊接产线" in (cdp.eval(JS_BODY_TEXT) or ""), timeout=15)
        check("业务数据即时变回中文", ok,
              "body_has_zh=%s" % ("座椅骨架焊接产线" in (cdp.eval(JS_BODY_TEXT) or "")))
        check("页面标题即时变回中文",
              wait_for(lambda: text_of(cdp, '[data-testid="page-title"]') == "项目概览", timeout=10),
              "title=%s" % text_of(cdp, '[data-testid="page-title"]'))
        check("侧边导航即时变回中文",
              text_of(cdp, '[data-testid="nav-overview"]').endswith("项目概览"),
              "nav=%s" % text_of(cdp, '[data-testid="nav-overview"]'))
        check("顶栏用户名切回中文",
              "范舒玲" in text_of(cdp, '[data-testid="user-chip"]'),
              "chip=%s" % text_of(cdp, '[data-testid="user-chip"]'))
        check("本地记忆更新为 zh", cdp.eval(JS_STORED_LOCALE) == "zh",
              "stored=%s" % cdp.eval(JS_STORED_LOCALE))

        # 再切回英文确认数据重新取数恢复英文
        click_testid(cdp, "lang-en")
        ok = wait_for(lambda: "Seat Frame Welding Line" in (cdp.eval(JS_BODY_TEXT) or ""), timeout=15)
        check("再次切英文后数据恢复英文", ok)
        click_testid(cdp, "lang-zh")
        wait_for(lambda: "座椅骨架焊接产线" in (cdp.eval(JS_BODY_TEXT) or ""), timeout=15)

        # ============================================ 8 全局异常
        section("8. 全局异常")
        errs = cdp.console_errors()
        check("无未捕获 JS 异常", not errs, "; ".join(errs[:3]))

    finally:
        if cdp:
            cdp.ws.close()
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except Exception:  # noqa: BLE001
            proc.kill()
        shutil.rmtree(profile, ignore_errors=True)

    total = len(_results)
    passed = sum(1 for _, ok, _ in _results if ok)
    print("\n" + "=" * 60)
    print("中英双语 E2E：%d/%d 通过" % (passed, total))
    print("=" * 60)
    for name, ok, detail in _results:
        if not ok:
            print("  未通过：%s %s" % (name, detail))
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
