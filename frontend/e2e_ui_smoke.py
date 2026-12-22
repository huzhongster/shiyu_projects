# -*- coding: utf-8 -*-
"""PMS-APQP 工作台 —— 前端 SPA 端到端 UI 冒烟（真实浏览器 / 纯标准库）。

覆盖用户视角的关键路径：
  1. 登录页 → 登录 → 进入工作台
  2. 侧边导航 11 个视图逐一可达且渲染出真数据（非占位符）
  3. 任务清单筛选 → 打开详情 → 状态流转 → 回查接口确认落库
  4. 甘特图 / 门评审 / 实时看板 关键元素就位
  5. 全局无未捕获异常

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

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "tests"))
from cdp_client import (CDP, connect, find_chrome, guard_write_target,  # noqa: E402
                        launch, wait_for)

BASE = os.environ.get("SMOKE_BASE", "http://127.0.0.1:8710")
DEBUG_PORT = int(os.environ.get("CDP_PORT", "9411"))
USER = os.environ.get("SMOKE_USER", "fan.shuling")
PASSWD = os.environ.get("SMOKE_PASS", "Faurecia@2026")
# 本套件会写库（任务红→黄→复原），默认只允许打临时测试服务。
ALLOW_WRITE = "--allow-write" in sys.argv

_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    _results.append((name, bool(ok), detail))
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", name, ("  " + detail) if detail else ""))
    return bool(ok)


def section(title: str) -> None:
    print("\n" + "=" * 68)
    print(title)
    print("=" * 68)


def api(path: str, token: str, method: str = "GET", body=None):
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
# SPA 用 React Router，导航通过点击侧边栏链接完成。
JS_NAV = """
(function() {
  var link = document.querySelector('.fx-sidebar a[href="%s"]');
  if (!link) return '';
  link.click();
  return 'clicked';
})()
"""

# 等待某个视图真正渲染出数据（排除骨架/占位符）
JS_ROW_COUNT = """
(function() {
  var t = document.querySelectorAll('.fx-main table.fx-table tbody tr');
  return t.length;
})()
"""

JS_KPI_NUMBERS = """
(function() {
  var els = document.querySelectorAll('.fx-kpi-value');
  var out = [];
  for (var i = 0; i < els.length; i++) {
    var t = (els[i].textContent || '').trim();
    if (t && t !== '—' && t !== '加载中…') out.push(t);
  }
  return out.length;
})()
"""


def main() -> int:
    chrome = find_chrome()
    if not chrome:
        print("找不到 Chrome/Edge", file=sys.stderr)
        return 2
    try:
        urllib.request.urlopen(BASE + "/health", timeout=5)
    except Exception as exc:  # noqa: BLE001
        print("后端不可达：%s" % exc, file=sys.stderr)
        return 2

    if not guard_write_target(BASE, allow_write=ALLOW_WRITE, script="e2e_ui_smoke.py"):
        return 2

    token = login_token()
    print("已取得 API 令牌，长度 %d" % len(token))

    profile = tempfile.mkdtemp(prefix="cdp-fx-")
    proc = launch(chrome, DEBUG_PORT, profile, size="1600,1050")
    cdp: CDP | None = None
    try:
        cdp = connect(DEBUG_PORT)
        cdp.call("Page.navigate", {"url": BASE + "/?lang=zh"})
        wait_for(lambda: cdp.eval("document.readyState === 'complete'"))

        # ---------------------------------------------------- 1 登录
        section("1. 登录流程")
        ok = wait_for(lambda: cdp.eval(
            "!!document.querySelector('.fx-login-card input#fx-user')"))
        check("登录页渲染出账号输入框", ok)

        cdp.eval("""(function(){
          var u=document.getElementById('fx-user'), p=document.getElementById('fx-pass');
          var set=Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value').set;
          set.call(u,%s); u.dispatchEvent(new Event('input',{bubbles:true}));
          set.call(p,%s); p.dispatchEvent(new Event('input',{bubbles:true}));
          return true;
        })()""" % (json.dumps(USER), json.dumps(PASSWD)))

        cdp.eval("""(function(){
          var b=document.querySelector('.fx-login-card button[type=submit]');
          if(b){b.click();return true;} return false;
        })()""")

        ok = wait_for(lambda: cdp.eval("!!document.querySelector('.fx-sidebar')"), timeout=20)
        check("登录成功并进入工作台（侧边栏出现）", ok)

        who = cdp.eval("(document.querySelector('.fx-userchip')||{}).textContent||''")
        check("顶栏显示当前用户", bool(who and "范舒玲" in who), "who=%s" % (who or "").strip()[:40])
        cdp.drain()

        # ---------------------------------------------------- 2 概览
        section("2. 项目概览")
        ok = wait_for(lambda: cdp.eval(JS_KPI_NUMBERS))
        check("概览 KPI 渲染出真实数值", bool(ok), "kpi_count=%s" % ok)

        proj = cdp.eval("""(function(){
          var el=document.querySelector('.fx-card-title'); return el?el.textContent.trim():'';
        })()""")
        check("项目主标题已渲染（含项目名 / 客户 / 编号）",
              bool(proj and "·" in proj and "PRJ-" in proj), "title=%s" % (proj or "")[:60])

        # 阶段进度条
        bars = cdp.eval("document.querySelectorAll('.fx-progress > span').length")
        check("阶段进度条已渲染", bool(bars and bars >= 3), "bars=%s" % bars)
        cdp.drain()

        # ---------------------------------------------------- 3 导航遍历
        section("3. 侧边导航 11 个视图")
        routes = [
            ("/tasks", "PMS 任务清单", "table.fx-table tbody tr"),
            ("/dispatch", "任务派工", ".fx-kpi"),
            ("/gantt", "项目甘特图", ".fx-gantt"),
            ("/launch", "投产管理", "table.fx-table tbody tr"),
            ("/deliverables", "交付物清单", "table.fx-table tbody tr"),
            ("/gates", "门评审", ".fx-kpi"),
            ("/meetings", "会议与邀请", "table.fx-table tbody tr"),
            ("/organization", "组织与角色", "table.fx-table tbody tr"),
            ("/dashboard", "实时看板", ".fx-kpi-value"),
            ("/assistant", "AI 项目助手", ".fx-chat"),
        ]
        for path, label, sel in routes:
            clicked = cdp.eval(JS_NAV % path)
            if not clicked:
                check("%s 导航链接存在" % label, False, "未找到 %s" % path)
                continue
            found = wait_for(lambda s=sel: cdp.eval(
                "(function(){return document.querySelectorAll(%s).length})()" % json.dumps(s)),
                timeout=18)
            cnt = cdp.eval("(function(){return document.querySelectorAll(%s).length})()"
                           % json.dumps(sel))
            check("%s 渲染出 %s" % (label, sel), bool(found), "count=%s" % cnt)

        # 自动化助手单独验证一条问答
        cdp.eval("""(function(){
          var inp=document.querySelector('.fx-chat')?document.querySelector('.fx-input'):null;
          if(!inp) return false;
          var set=Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value').set;
          set.call(inp,'现在有哪些红灯任务？'); inp.dispatchEvent(new Event('input',{bubbles:true}));
          var f=inp.closest('form'); if(f){f.dispatchEvent(new Event('submit',{bubbles:true,cancelable:true}));}
          return true;
        })()""")
        ok = wait_for(lambda: cdp.eval(
            "document.querySelectorAll('.fx-msg.bot').length >= 2"), timeout=20)
        check("AI 助手返回回答气泡", bool(ok),
              "bot_msgs=%s" % cdp.eval("document.querySelectorAll('.fx-msg.bot').length"))
        cdp.drain()

        # ---------------------------------------------------- 4 任务状态流转
        section("4. 任务状态流转（写操作 + 落库回查）")
        cdp.eval(JS_NAV % "/tasks")
        wait_for(lambda: cdp.eval("document.querySelectorAll('table.fx-table tbody tr').length > 0"),
                 timeout=18)

        row_count = cdp.eval("document.querySelectorAll('table.fx-table tbody tr').length")
        check("任务清单渲染出数据行", bool(row_count and row_count > 0), "rows=%s" % row_count)

        # 选一个「红且无证据」的任务：点击证据按钮必然 红 -> 黄，期望值唯一。
        st0, reds = api("/api/v1/tasks?status=%s" % urllib.parse.quote("红"), token)
        target = None
        for it in (reds or {}).get("items", []):
            if not it["evidence_uploaded"] and not it["approved"]:
                target = it
                break
        check("找到「红·无证据」任务用于流转验证", target is not None,
              "wbs=%s" % (target["wbs_code"] if target else "无"))

        if target is None:
            cdp.drain()
        else:
            tgt = target
            tgt_id, tgt_wbs = tgt["id"], tgt["wbs_code"]

            # 通过 URL 直达并把该任务筛选到首行（用关键字定位）
            cdp.eval("""(function(){
              var inp=document.querySelector('.fx-toolbar input.fx-input');
              if(!inp) return false;
              var set=Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value').set;
              set.call(inp,%s); inp.dispatchEvent(new Event('input',{bubbles:true}));
              return true;
            })()""" % json.dumps(tgt_wbs))
            time.sleep(2.0)

            shown = cdp.eval("""(function(){
              var td=document.querySelector('table.fx-table tbody tr td');
              return td?td.textContent.trim():'';
            })()""")
            check("筛选后首行为目标任务", shown == tgt_wbs, "shown=%s want=%s" % (shown, tgt_wbs))

            cdp.eval("""(function(){
              var tr=document.querySelector('table.fx-table tbody tr');
              if(tr){tr.click();return true;} return false;
            })()""")
            ok = wait_for(lambda: cdp.eval("!!document.querySelector('.fx-modal')"), timeout=15)
            check("任务详情弹窗打开", ok)

            # 弹窗打开后 detail 仍在异步加载，footer 只有「关闭」。
            # 必须等业务按钮渲染出来再点击，否则点到空集合。
            ok2 = wait_for(lambda: cdp.eval("""(function(){
              var btns=document.querySelectorAll('.fx-modal-foot button');
              for(var i=0;i<btns.length;i++){
                if((btns[i].textContent||'').indexOf('证据')>=0) return true;
              }
              return false;
            })()"""), timeout=15)
            check("详情加载完成（证据按钮出现）", ok2)

            if ok and ok2:
                clicked = cdp.eval("""(function(){
                  var btns=document.querySelectorAll('.fx-modal-foot button');
                  for(var i=0;i<btns.length;i++){
                    var t=(btns[i].textContent||'').trim();
                    if(t.indexOf('证据')>=0){btns[i].click();return t;}
                  }
                  return '';
                })()""")
                check("触发「标记已上传证据」", "标记" in (clicked or ""), "btn=%s" % clicked)

                time.sleep(2.5)
                st2, after_list = api("/api/v1/tasks?keyword=%s" % tgt_wbs, token)
                after = after_list["items"][0] if (st2 == 200 and after_list["items"]) else None
                check("证据已落库（回查接口确认）", bool(after and after["evidence_uploaded"]),
                      "evidence=%s" % (after["evidence_uploaded"] if after else "?"))
                check("状态按规则 红 -> 黄", bool(after and after["status"] == "黄"),
                      "status=%s" % (after["status"] if after else "?"))

                # 复原：再点一次撤销证据，回到红
                cdp.eval("""(function(){
                  var btns=document.querySelectorAll('.fx-modal-foot button');
                  for(var i=0;i<btns.length;i++){
                    if((btns[i].textContent||'').indexOf('证据')>=0){btns[i].click();return true;}
                  }
                  return false;
                })()""")
                time.sleep(2.5)
                st3, restored_list = api("/api/v1/tasks?keyword=%s" % tgt_wbs, token)
                restored = (restored_list["items"][0]
                            if (st3 == 200 and restored_list["items"]) else None)
                check("数据已复原为红", bool(restored and restored["status"] == "红"),
                      "status=%s" % (restored["status"] if restored else "?"))

                cdp.eval("""(function(){
                  var b=document.querySelector('.fx-modal-head button');
                  if(b){b.click();return true;} return false;
                })()""")

        # 筛选器验证：先重新进入任务页（清空关键字残留），再按「红」筛选
        cdp.eval(JS_NAV % "/overview")
        time.sleep(1.0)
        cdp.eval(JS_NAV % "/tasks")
        wait_for(lambda: cdp.eval("document.querySelectorAll('table.fx-table tbody tr').length > 0"),
                 timeout=18)
        # 显式点击「重置」清空全部筛选条件
        cdp.eval("""(function(){
          var btns=document.querySelectorAll('.fx-card-head button');
          for(var i=0;i<btns.length;i++){
            if((btns[i].textContent||'').indexOf('重置')>=0){btns[i].click();return true;}
          }
          return false;
        })()""")
        time.sleep(2.0)

        cdp.eval("""(function(){
          var s=document.querySelectorAll('.fx-toolbar select');
          if(!s.length) return false;
          var set=Object.getOwnPropertyDescriptor(window.HTMLSelectElement.prototype,'value').set;
          set.call(s[0],'红'); s[0].dispatchEvent(new Event('change',{bubbles:true}));
          return true;
        })()""")
        time.sleep(2.5)
        all_red = cdp.eval("""(function(){
          var rows=document.querySelectorAll('table.fx-table tbody tr');
          if(!rows.length) return -1;
          var bad=0;
          for(var i=0;i<rows.length;i++){
            var cells=rows[i].querySelectorAll('td');
            /* 状态列是倒数第 2 列（末列是「操作」列） */
            var badge=cells[cells.length-2];
            var txt=badge?(badge.textContent||'').trim():'';
            if(txt!=='红') bad++;
          }
          return bad;
        })()""")
        rows_now = cdp.eval("document.querySelectorAll('table.fx-table tbody tr').length")
        check("按「红」筛选后列表只剩红灯", all_red == 0 and rows_now > 0,
              "non_red_rows=%s rows=%s" % (all_red, rows_now))

        # 复原筛选，避免影响后续检查
        cdp.eval("""(function(){
          var btns=document.querySelectorAll('.fx-card-head button');
          for(var i=0;i<btns.length;i++){
            if((btns[i].textContent||'').indexOf('重置')>=0){btns[i].click();return true;}
          }
          return false;
        })()""")
        time.sleep(1.5)

        cdp.drain()

        # ---------------------------------------------------- 4b 新增/删除 UI
        section("4b. 新增 / 删除界面入口（PM 角色）")
        cdp.eval(JS_NAV % "/tasks")
        wait_for(lambda: cdp.eval("document.querySelectorAll('table.fx-table tbody tr').length > 0"),
                 timeout=18)

        # 「新增任务」按钮在筛选卡片的 extra 区
        has_add = cdp.eval("""(function(){
          var btns=document.querySelectorAll('.fx-card-head button');
          for(var i=0;i<btns.length;i++){
            if((btns[i].textContent||'').indexOf('新增任务')>=0) return true;
          }
          return false;
        })()""")
        check("任务页出现「新增任务」按钮", bool(has_add))

        # 行内「删除」按钮
        has_del = cdp.eval("""(function(){
          var rows=document.querySelectorAll('table.fx-table tbody tr');
          if(!rows.length) return false;
          var btns=rows[0].querySelectorAll('td:last-child button');
          for(var i=0;i<btns.length;i++){
            if((btns[i].textContent||'').indexOf('删除')>=0) return true;
          }
          return false;
        })()""")
        check("任务行出现「删除」按钮", bool(has_del))

        test_wbs = "SMOKE-UI-%d" % (int(time.time()) % 100000)

        if has_add:
            cdp.eval("""(function(){
              var btns=document.querySelectorAll('.fx-card-head button');
              for(var i=0;i<btns.length;i++){
                if((btns[i].textContent||'').indexOf('新增任务')>=0){btns[i].click();return true;}
              }
              return false;
            })()""")
            ok = wait_for(lambda: cdp.eval(
                "!!document.querySelector('.fx-modal input.fx-input')"), timeout=15)
            check("新增任务弹窗打开", ok)

            # 填写 WBS / 任务名；阶段与责任人用默认值
            filled = cdp.eval("""(function(){
              var inputs=document.querySelectorAll('.fx-modal input.fx-input');
              if(inputs.length<2) return false;
              var set=Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value').set;
              set.call(inputs[0],%s); inputs[0].dispatchEvent(new Event('input',{bubbles:true}));
              set.call(inputs[1],%s); inputs[1].dispatchEvent(new Event('input',{bubbles:true}));
              return true;
            })()""" % (json.dumps(test_wbs), json.dumps("【UI 冒烟】新增任务验证")))
            check("新增任务表单已填写", bool(filled))

            cdp.eval("""(function(){
              var btns=document.querySelectorAll('.fx-modal-foot button');
              for(var i=0;i<btns.length;i++){
                if((btns[i].textContent||'').indexOf('创建任务')>=0){btns[i].click();return true;}
              }
              return false;
            })()""")
            time.sleep(2.5)

            st, created = api("/api/v1/tasks?keyword=%s" % test_wbs, token)
            hit = created["items"][0] if (st == 200 and created["items"]) else None
            check("新增任务已落库", hit is not None, "wbs=%s" % test_wbs)
            check("新增任务起步为红灯", bool(hit and hit["status"] == "红"),
                  "status=%s" % (hit["status"] if hit else "?"))

            modal_closed = cdp.eval("!document.querySelector('.fx-modal')")
            check("创建后弹窗自动关闭", bool(modal_closed))

            # ---- 界面删除（走二次确认）----
            if hit:
                new_id = hit["id"]
                cdp.eval("""(function(){
                  var s=document.querySelector('.fx-toolbar input.fx-input');
                  if(!s) return false;
                  var set=Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value').set;
                  set.call(s,%s); s.dispatchEvent(new Event('input',{bubbles:true}));
                  return true;
                })()""" % json.dumps(test_wbs))
                time.sleep(2.2)

                cdp.eval("""(function(){
                  var rows=document.querySelectorAll('table.fx-table tbody tr');
                  if(!rows.length) return false;
                  var btns=rows[0].querySelectorAll('td:last-child button');
                  for(var i=0;i<btns.length;i++){
                    if((btns[i].textContent||'').indexOf('删除')>=0){btns[i].click();return true;}
                  }
                  return false;
                })()""")
                ok = wait_for(lambda: cdp.eval("""(function(){
                  var m=document.querySelector('.fx-modal');
                  return !!(m && (m.textContent||'').indexOf('删除任务')>=0);
                })()"""), timeout=12)
                check("删除确认弹窗出现", ok)

                cdp.eval("""(function(){
                  var btns=document.querySelectorAll('.fx-modal-foot button');
                  for(var i=0;i<btns.length;i++){
                    if((btns[i].textContent||'').indexOf('确认删除')>=0){btns[i].click();return true;}
                  }
                  return false;
                })()""")
                time.sleep(2.5)

                st2, after = api("/api/v1/tasks?keyword=%s" % test_wbs, token)
                gone = not (st2 == 200 and after.get("items"))
                check("界面删除后列表不再返回该任务", gone)
                detail_code = api("/api/v1/tasks/%d" % new_id, token)[0]
                check("软删除后详情返回 404", detail_code == 404, "code=%s" % detail_code)

        cdp.drain()

        # ---------------------------------------------------- 5 门评审交互
        section("5. 门评审视图")
        cdp.eval(JS_NAV % "/gates")
        wait_for(lambda: cdp.eval("document.querySelectorAll('.fx-kpi').length >= 4"), timeout=18)
        gates = cdp.eval("""(function(){
          var out=[]; var els=document.querySelectorAll('.fx-kpi .fx-kpi-label');
          for(var i=0;i<els.length;i++) out.push((els[i].textContent||'').trim());
          return out.join('|');
        })()""")
        check("四个门评审卡片渲染", all(g in gates for g in ["GR2A", "GR2B", "GR3", "GR4"]),
              "cards=%s" % gates[:80])

        act_tables = cdp.eval("document.querySelectorAll('table.fx-table').length")
        check("决策 / 行动项表格渲染", bool(act_tables and act_tables >= 2), "tables=%s" % act_tables)
        cdp.drain()

        # ---------------------------------------------------- 6 实时看板
        section("6. 实时看板（SSE）")
        cdp.eval(JS_NAV % "/dashboard")
        wait_for(lambda: cdp.eval("document.querySelectorAll('.fx-kpi-value').length >= 5"),
                 timeout=18)
        live = cdp.eval("""(function(){
          var els=document.querySelectorAll('.fx-kpi-value');
          return els.length? (els[0].textContent||'').trim() : '';
        })()""")
        check("看板实时连接状态已渲染", bool(live), "conn=%s" % live)

        topbar_live = cdp.eval("""(function(){
          var d=document.querySelector('.fx-topbar .fx-live-dot');
          return d? (d.className||'') : '';
        })()""")
        check("顶栏实时指示灯处于已连接态", "on" in (topbar_live or ""), "cls=%s" % topbar_live)
        cdp.drain()

        # ---------------------------------------------------- 7 控制台
        section("7. 全局异常检查")
        errs = [e for e in cdp.console_errors() if "favicon" not in e.lower()]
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

    # ---------------------------------------------------- 汇总
    total = len(_results)
    passed = sum(1 for _, ok, _ in _results if ok)
    print("\n" + "=" * 68)
    print("前端 UI 冒烟汇总")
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
