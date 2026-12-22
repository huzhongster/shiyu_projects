# -*- coding: utf-8 -*-
"""前端边界测试（真实浏览器 / 纯标准库 CDP）。

覆盖用户视角的“非法输入 / 异常路径”，验证前端能优雅降级而不是崩溃：

  1. 登录表单边界：空账号 / 空口令 / 错误口令 / 未知账号 → 就地提示，停留登录页
  2. 未知路由兜底：手动跳转到不存在的路径 → 重定向到概览，无未捕获异常
  3. 任务筛选空态：搜索不存在的关键字 → 显示空态而非报错
  4. 新增任务弹窗校验：必填缺失、开始周越界、结束周倒置 → 前端即时拦截；合法创建成功
  5. 全局异常：整个过程无未捕获 JS 异常

依赖：被测服务需在运行（通常由 ``run_e2e.py`` 自动拉起）。
退出码：0 全过；1 有失败；2 环境不具备。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cdp_client import (CDP, connect, find_chrome, guard_write_target,  # noqa: E402
                        launch, wait_for)

BASE = os.environ.get("SMOKE_BASE", "http://127.0.0.1:8710")
DEBUG_PORT = int(os.environ.get("CDP_PORT", "9415"))
USER = os.environ.get("BOUNDARY_USER", "fan.shuling")     # PM：可新增/删除
PASSWD = os.environ.get("BOUNDARY_PASS", "Faurecia@2026")
# 本套件会写库（弹窗合法创建任务后再删除），默认只允许打临时测试服务。
ALLOW_WRITE = "--allow-write" in sys.argv

_results: list[tuple[str, bool, str]] = []
NEW_WBS = "E2E-BND-99"


def check(name: str, ok: bool, detail: str = "") -> bool:
    _results.append((name, bool(ok), detail))
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", name, ("  " + detail) if detail else ""))
    return bool(ok)


def section(title: str) -> None:
    print("\n" + "=" * 68)
    print(title)
    print("=" * 68)


# ------------------------------------------------------------------ HTTP 辅助
def api(path: str, token: str = "", method: str = "GET", body=None):
    req = urllib.request.Request(
        BASE + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = r.read().decode()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except Exception:  # noqa: BLE001
            return e.code, raw


def login_token() -> str:
    st, data = api("/api/v1/auth/login", "", "POST", {"username": USER, "password": PASSWD})
    if st != 200:
        raise RuntimeError("登录失败 %s %s" % (st, data))
    return data["access_token"]


# ---------------------------------------------------------------- 页面脚本
JS_NAV = """
(function() {
  var link = document.querySelector('.fx-sidebar a[href="%s"]');
  if (!link) return '';
  link.click();
  return 'clicked';
})()
"""

# React 受控组件必须走原生 setter + 派发事件，否则 onChange 不触发
JS_SET_INPUT = """
(function() {
  var el = document.querySelector(%s);
  if (!el) return false;
  var proto = el.tagName === 'SELECT' ? window.HTMLSelectElement.prototype
                                       : window.HTMLInputElement.prototype;
  var setter = Object.getOwnPropertyDescriptor(proto, 'value').set;
  setter.call(el, %s);
  el.dispatchEvent(new Event('input', { bubbles: true }));
  el.dispatchEvent(new Event('change', { bubbles: true }));
  return true;
})()
"""

JS_CLICK_TEXT = """
(function() {
  var root = document.querySelector(%s) || document;
  var btns = root.querySelectorAll('button');
  for (var i = 0; i < btns.length; i++) {
    if ((btns[i].textContent || '').indexOf(%s) >= 0) { btns[i].click(); return true; }
  }
  return false;
})()
"""

JS_LAST_TOAST = """
(function() {
  var t = document.querySelectorAll('.fx-toasts .fx-toast');
  return t.length ? (t[t.length - 1].textContent || '') : '';
})()
"""

JS_ROW_COUNT = "document.querySelectorAll('.fx-main table.fx-table tbody tr').length"
JS_MODAL_OPEN = "!!document.querySelector('.fx-modal')"
JS_ERR_TOAST = """
(function() {
  var t = document.querySelectorAll('.fx-toasts .fx-toast.err');
  return t.length ? (t[t.length - 1].textContent || '') : '';
})()
"""
JS_LOGIN_ERR = """
(function() {
  var e = document.querySelector('.fx-login-card .fx-error');
  return e ? (e.textContent || '').trim() : '';
})()
"""


def set_input(cdp: CDP, selector: str, value: str) -> bool:
    return bool(cdp.eval(JS_SET_INPUT % (json.dumps(selector), json.dumps(value))))


def click_text(cdp: CDP, text: str, scope: str = "document") -> bool:
    return bool(cdp.eval(JS_CLICK_TEXT % (json.dumps(scope), json.dumps(text))))


def on_login_page(cdp: CDP) -> bool:
    return bool(cdp.eval("!!document.querySelector('.fx-login-card')"))


def expect_toast(cdp: CDP, expected: str, timeout: float = 12.0) -> bool:
    return wait_for(lambda: expected in (cdp.eval(JS_LAST_TOAST) or ""), timeout=timeout)


def login_submit(cdp: CDP, user: str, pw: str) -> None:
    set_input(cdp, "#fx-user", user)
    set_input(cdp, "#fx-pass", pw)
    click_text(cdp, "登录", ".fx-login-card")


def main() -> int:
    if not guard_write_target(BASE, allow_write=ALLOW_WRITE,
                              script="tests/e2e_boundary.py"):
        return 2

    chrome = find_chrome()
    if not chrome:
        print("找不到 Chrome/Chromium", file=sys.stderr)
        return 2

    profile = tempfile.mkdtemp(prefix="cdp-boundary-")
    proc = launch(chrome, DEBUG_PORT, profile, size="1600,1050")
    cdp: CDP | None = None
    try:
        cdp = connect(DEBUG_PORT)
        cdp.call("Page.navigate", {"url": BASE + "/?lang=zh"})
        wait_for(lambda: cdp.eval("document.readyState === 'complete'"))
        if not wait_for(lambda: cdp.eval("!!document.querySelector('.fx-login-card input#fx-user')"),
                        timeout=25):
            print("登录页未渲染", file=sys.stderr)
            return 2

        # ================================================ 1 登录表单边界
        section("1. 登录表单边界")
        token = login_token()

        # 1a 空账号
        login_submit(cdp, "", PASSWD)
        ok = wait_for(lambda: bool(cdp.eval(JS_LOGIN_ERR)), timeout=12)
        check("空账号提交后就地报错", ok, "err=%s" % cdp.eval(JS_LOGIN_ERR))
        check("空账号未进入工作台", on_login_page(cdp))

        # 1b 空口令
        login_submit(cdp, USER, "")
        ok = wait_for(lambda: bool(cdp.eval(JS_LOGIN_ERR)), timeout=12)
        check("空口令提交后就地报错", ok, "err=%s" % cdp.eval(JS_LOGIN_ERR))
        check("空口令未进入工作台", on_login_page(cdp))

        # 1c 错误口令
        login_submit(cdp, USER, "wrong-password")
        ok = wait_for(lambda: bool(cdp.eval(JS_LOGIN_ERR)), timeout=12)
        check("错误口令提交后就地报错", ok, "err=%s" % cdp.eval(JS_LOGIN_ERR))
        check("错误口令未进入工作台", on_login_page(cdp))

        # 1d 未知账号
        login_submit(cdp, "ghost.user", PASSWD)
        ok = wait_for(lambda: bool(cdp.eval(JS_LOGIN_ERR)), timeout=12)
        check("未知账号提交后就地报错", ok, "err=%s" % cdp.eval(JS_LOGIN_ERR))
        check("未知账号未进入工作台", on_login_page(cdp))

        # 1e 正确账号
        login_submit(cdp, USER, PASSWD)
        ok = wait_for(lambda: cdp.eval("!!document.querySelector('.fx-sidebar')"), timeout=25)
        check("正确账号可正常进入工作台", ok)

        # ================================================ 2 未知路由兜底
        section("2. 未知路由兜底")
        cdp.drain()
        cdp.eval("""(function(){
          window.history.pushState({}, '', '/no-such-page-xyz');
          window.dispatchEvent(new PopStateEvent('popstate'));
          return true;
        })()""")
        ok = wait_for(lambda: cdp.eval("location.pathname === '/overview'"), timeout=12)
        check("未知路由重定向到 /overview", ok, "path=%s" % cdp.eval("location.pathname"))
        # 概览页 KPI 行依赖异步数据，重定向后需等接口回来再断言
        wait_for(lambda: bool(cdp.eval("!!document.querySelector('.fx-main .fx-kpi-row')")),
                 timeout=15)
        rendered = cdp.eval("""(function(){
          var t = document.querySelector('.fx-main .fx-page-title');
          return JSON.stringify({
            title: t ? (t.textContent || '').trim() : '',
            kpi: !!document.querySelector('.fx-main .fx-kpi-row')
          });
        })()""")
        info = json.loads(rendered or "{}")
        check("重定向后视图仍正常渲染",
              bool(info.get("title")) and bool(info.get("kpi")), "info=%s" % rendered)

        # ================================================ 3 任务筛选空态
        section("3. 任务筛选空态")
        cdp.eval(JS_NAV % "/tasks")
        wait_for(lambda: (cdp.eval(JS_ROW_COUNT) or 0) > 0, timeout=20)
        before_none = cdp.eval(JS_ROW_COUNT)
        check("任务页初始渲染出数据行", bool(before_none and before_none > 0), "rows=%s" % before_none)

        set_input(cdp, ".fx-toolbar input.fx-input", "__NO_MATCH_KEYWORD__")
        ok = wait_for(lambda: (cdp.eval(JS_ROW_COUNT) or 0) == 0, timeout=12)
        empty_text = cdp.eval("""(function(){
          var e = document.querySelector('.fx-empty');
          return e ? (e.textContent || '').trim() : '';
        })()""")
        check("不存在的关键字筛选后无数据行", ok, "rows=%s" % cdp.eval(JS_ROW_COUNT))
        check("显示空态提示而非报错", "没有符合条件" in (empty_text or ""), "empty=%s" % empty_text)

        # 复位筛选
        click_text(cdp, "重置", ".fx-card-head")
        wait_for(lambda: (cdp.eval(JS_ROW_COUNT) or 0) > 0, timeout=15)

        # ================================================ 4 新增任务弹窗校验
        section("4. 新增任务弹窗校验边界")
        click_text(cdp, "新增任务", ".fx-card-head")
        ok = wait_for(lambda: cdp.eval(JS_MODAL_OPEN), timeout=15)
        check("新增任务弹窗可打开", ok)

        rows_before = cdp.eval(JS_ROW_COUNT)

        # 4a 必填缺失：WBS 为空
        cdp.drain()
        click_text(cdp, "创建任务", ".fx-modal-foot")
        check("WBS 为空时前端拦截", expect_toast(cdp, "请填写 WBS 编号"),
              "toast=%s" % cdp.eval(JS_LAST_TOAST))
        check("拦截后弹窗保持打开", cdp.eval(JS_MODAL_OPEN))

        # 4b 必填缺失：任务名为空
        set_input(cdp, '.fx-modal input[placeholder="如 Phase 3-A-07"]', NEW_WBS)
        click_text(cdp, "创建任务", ".fx-modal-foot")
        check("任务名为空时前端拦截", expect_toast(cdp, "请填写任务名称"),
              "toast=%s" % cdp.eval(JS_LAST_TOAST))

        # 4c 开始周越界
        set_input(cdp, '.fx-modal input[placeholder="填写任务名称"]', "边界校验任务")
        set_input(cdp, '.fx-modal input[placeholder="W 起始"]', "0")
        click_text(cdp, "创建任务", ".fx-modal-foot")
        check("开始周 < 1 时前端拦截", expect_toast(cdp, "W1–W80"),
              "toast=%s" % cdp.eval(JS_LAST_TOAST))

        # 4d 结束周早于开始周
        set_input(cdp, '.fx-modal input[placeholder="W 起始"]', "5")
        set_input(cdp, '.fx-modal input[placeholder="W 结束"]', "2")
        click_text(cdp, "创建任务", ".fx-modal-foot")
        check("结束周早于开始周时前端拦截", expect_toast(cdp, "结束周不能早于开始周"),
              "toast=%s" % cdp.eval(JS_LAST_TOAST))
        check("全部拦截后未产生新行", cdp.eval(JS_ROW_COUNT) == rows_before,
              "before=%s now=%s" % (rows_before, cdp.eval(JS_ROW_COUNT)))

        # 4e 合法提交
        set_input(cdp, '.fx-modal input[placeholder="W 结束"]', "8")
        click_text(cdp, "创建任务", ".fx-modal-foot")
        ok = wait_for(lambda: not cdp.eval(JS_MODAL_OPEN), timeout=15)
        check("合法参数提交后弹窗关闭", ok)

        st, found = api("/api/v1/tasks?keyword=%s" % urllib.parse.quote(NEW_WBS), token)
        items = (found or {}).get("items") or []
        check("新任务已落库（回查接口确认）", st == 200 and len(items) == 1,
              "status=%s count=%s" % (st, len(items)))

        # 4f 重复 WBS：再次打开弹窗用同一 WBS，服务端应拒绝并提示
        cdp.eval(JS_NAV % "/overview")
        time.sleep(0.8)
        cdp.eval(JS_NAV % "/tasks")
        wait_for(lambda: (cdp.eval(JS_ROW_COUNT) or 0) > 0, timeout=18)
        click_text(cdp, "新增任务", ".fx-card-head")
        wait_for(lambda: cdp.eval(JS_MODAL_OPEN), timeout=15)
        cdp.drain()
        set_input(cdp, '.fx-modal input[placeholder="如 Phase 3-A-07"]', NEW_WBS)
        set_input(cdp, '.fx-modal input[placeholder="填写任务名称"]', "重复编号任务")
        # 双语改造后错误提示为「弹窗标题 + 本地化错误文案」；先等上一条成功提示
        # 自然消失，再提交并只认错误类提示（.fx-toast.err），避免读到残留旧提示。
        wait_for(lambda: not (cdp.eval(JS_LAST_TOAST) or ""), timeout=12)
        click_text(cdp, "创建任务", ".fx-modal-foot")
        seen = {"text": ""}

        def _dup_toast() -> bool:
            txt = cdp.eval(JS_ERR_TOAST) or ""
            if txt:
                seen["text"] = txt
            return bool(txt)

        got = wait_for(_dup_toast, timeout=15)
        check("重复 WBS 服务端拒绝并提示失败", got and "新增任务" in seen["text"],
              "toast=%s" % seen["text"])
        check("重复提交弹窗仍打开（可修正）", cdp.eval(JS_MODAL_OPEN))
        click_text(cdp, "取消", ".fx-modal-foot")

        # 清理：删除本次创建的边界任务，保持库干净
        if st == 200 and items:
            api("/api/v1/tasks/%s" % items[0]["id"], token, "DELETE")

        # ================================================ 5 全局异常
        section("5. 全局异常检查")
        # 说明：本节会故意制造一次 409（重复 WBS），浏览器会把非 2xx 响应记为
        # 控制台 error（"Failed to load resource ... 409"）。那是网络层噪声，
        # 不是未捕获的 JS 异常，需要过滤掉；favicon 缺失同理。
        errs = [
            e for e in cdp.console_errors()
            if "favicon" not in e.lower()
            and "failed to load resource" not in e.lower()
        ]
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
    print("\n" + "=" * 68)
    print("前端边界测试汇总")
    print("=" * 68)
    print("  通过 %d/%d" % (passed, total))
    if passed != total:
        print("  失败项：")
        for name, ok, detail in _results:
            if not ok:
                print("    - %s  %s" % (name, detail))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
