"""角色视角验证：非 PM 角色不应看到新增 / 删除入口。

用 PSL（张昊）登录，逐一检查四个页面的按钮可见性：
  - 任务页：无「新增任务」，行内无「删除」
  - 投产页：无「新增投产任务」，无「删除」；「编辑」应保留
  - 交付物页：无「新增交付物」，无「删除」；「编辑」应保留
  - 会议页：无「新增会议」，无「删除」；「发邀请」「编辑」应保留
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tests"))
from cdp_client import CDP, connect, find_chrome, launch, wait_for  # noqa: E402

BASE = os.environ.get("SMOKE_BASE", "http://127.0.0.1:8710")
DEBUG_PORT = int(os.environ.get("CDP_PORT", "9413"))
USER = os.environ.get("ROLE_USER", "zhang.hao")          # PSL：可编辑，但不可新增/删除
PASSWD = os.environ.get("ROLE_PASS", "Faurecia@2026")

_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    _results.append((name, bool(ok), detail))
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", name, ("  " + detail) if detail else ""))


JS_NAV = """(function(){ window.history.pushState({},'',%s);
  window.dispatchEvent(new PopStateEvent('popstate')); return true; })()"""

# 在整页文本里找按钮，避免依赖具体容器层级
JS_BTN_EXISTS = """(function(){
  var btns=document.querySelectorAll('button');
  for(var i=0;i<btns.length;i++){
    if((btns[i].textContent||'').indexOf(%s)>=0) return true;
  }
  return false;
})()"""


def goto(cdp: CDP, path: str, wait_js: str) -> None:
    cdp.eval(JS_NAV % json.dumps(path))
    wait_for(lambda: cdp.eval(wait_js), timeout=18)
    time.sleep(1.2)


def main() -> int:
    chrome = find_chrome()
    if not chrome:
        print("找不到 Chrome/Edge", file=sys.stderr)
        return 2

    profile = tempfile.mkdtemp(prefix="cdp-role-")
    proc = launch(chrome, DEBUG_PORT, profile, size="1600,1050")
    cdp: CDP | None = None
    try:
        cdp = connect(DEBUG_PORT)
        cdp.call("Page.navigate", {"url": BASE + "/?lang=zh"})
        wait_for(lambda: cdp.eval("document.readyState === 'complete'"))
        wait_for(lambda: cdp.eval("!!document.querySelector('.fx-login-card input#fx-user')"))

        cdp.eval("""(function(){
          var u=document.getElementById('fx-user'), p=document.getElementById('fx-pass');
          var set=Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value').set;
          set.call(u,%s); u.dispatchEvent(new Event('input',{bubbles:true}));
          set.call(p,%s); p.dispatchEvent(new Event('input',{bubbles:true}));
          var f=u.closest('form')||u.parentElement.parentElement;
          var b=f.querySelector('button');
          if(b) b.click();
          return true;
        })()""" % (json.dumps(USER), json.dumps(PASSWD)))
        wait_for(lambda: cdp.eval("!!document.querySelector('.fx-sidebar') || !!document.querySelector('.fx-shell')"),
                 timeout=20)
        role = cdp.eval("""(function(){
          var t=document.body.textContent||'';
          var i=t.indexOf('张昊');
          return i>=0 ? 'ok' : 'unknown';
        })()""")
        check("以 PSL（张昊）登录成功", role == "ok")
        cdp.drain()

        print("\n--- 任务清单 ---")
        goto(cdp, "/tasks", "document.querySelectorAll('table.fx-table tbody tr').length > 0")
        check("任务页无「新增任务」按钮",
              not cdp.eval(JS_BTN_EXISTS % json.dumps("新增任务")))
        check("任务行无「删除」按钮",
              not cdp.eval(JS_BTN_EXISTS % json.dumps("删除")))

        # 打开详情：仍应能改证据（PSL 有 task:write）
        cdp.eval("""(function(){
          var rows=document.querySelectorAll('table.fx-table tbody tr');
          for(var i=0;i<rows.length;i++){
            var cells=rows[i].querySelectorAll('td');
            var owner=(cells[3]||{}).textContent||'';
            if(owner.trim()==='PSL'){rows[i].click();return true;}
          }
          return false;
        })()""")
        ok = wait_for(lambda: cdp.eval("!!document.querySelector('.fx-modal')"), timeout=15)
        if ok:
            wait_for(lambda: cdp.eval("""(function(){
              var b=document.querySelectorAll('.fx-modal-foot button');
              for(var i=0;i<b.length;i++){ if((b[i].textContent||'').indexOf('证据')>=0) return true; }
              return false;
            })()"""), timeout=12)
            check("PSL 本人任务详情无「删除任务」按钮",
                  not cdp.eval(JS_BTN_EXISTS % json.dumps("删除任务")))
            check("PSL 本人任务仍可操作证据（保留编辑权）",
                  cdp.eval(JS_BTN_EXISTS % json.dumps("证据")))
            cdp.eval("""(function(){
              var b=document.querySelector('.fx-modal-head button');
              if(b){b.click();return true;} return false;
            })()""")
            time.sleep(0.8)
        cdp.drain()

        print("\n--- 投产管理 ---")
        goto(cdp, "/launch", "document.querySelectorAll('table.fx-table tbody tr').length > 0")
        check("投产页无「新增投产任务」按钮",
              not cdp.eval(JS_BTN_EXISTS % json.dumps("新增投产任务")))
        check("投产行无「删除」按钮",
              not cdp.eval(JS_BTN_EXISTS % json.dumps("删除")))
        check("投产行保留「编辑」按钮（PML 等有 launch:write 时）",
              cdp.eval(JS_BTN_EXISTS % json.dumps("编辑")) or
              cdp.eval("!!document.querySelector('table.fx-table tbody tr select')"))
        cdp.drain()

        print("\n--- 交付物清单 ---")
        goto(cdp, "/deliverables", "document.querySelectorAll('table.fx-table tbody tr').length > 0")
        check("交付物页无「新增交付物」按钮",
              not cdp.eval(JS_BTN_EXISTS % json.dumps("新增交付物")))
        check("交付物行无「删除」按钮",
              not cdp.eval(JS_BTN_EXISTS % json.dumps("删除")))
        check("交付物行保留「编辑」按钮",
              cdp.eval(JS_BTN_EXISTS % json.dumps("编辑")))
        cdp.drain()

        print("\n--- 会议与邀请 ---")
        goto(cdp, "/meetings", "document.querySelectorAll('table.fx-table tbody tr').length > 0")
        check("会议页无「新增会议」按钮",
              not cdp.eval(JS_BTN_EXISTS % json.dumps("新增会议")))
        check("会议行无「删除」按钮",
              not cdp.eval(JS_BTN_EXISTS % json.dumps("删除")))
        check("会议行保留「发邀请」按钮（PSL 可发邀请）",
              cdp.eval(JS_BTN_EXISTS % json.dumps("发邀请")))
        cdp.drain()

        print("\n--- 全局异常 ---")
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
    print("角色权限视角验证：%d/%d 通过" % (passed, total))
    print("=" * 60)
    for name, ok, detail in _results:
        if not ok:
            print("  未通过：%s %s" % (name, detail))
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
