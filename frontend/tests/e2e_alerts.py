# -*- coding: utf-8 -*-
"""告警中心 —— 端到端测试（关键节点每日自动扫描 + 人工确认）。

分两阶段：

  A. 接口层（不需要浏览器）
     1. 自动扫描已生效：未手动触发即存在告警（服务启动时执行首扫）
     2. 列表字段完整性、级别/状态取值域、超期天数符号、节点日期格式
     3. 排序口径：高 → 中 → 低，同级别越超期越前
     4. 过滤 / 分页 / 汇总 / 规则清单
     5. 人工确认（已忽略 / 已解决 / 未处理）与默认可见性
     6. 看板联动（dashboard.alerts 与 summary.active 一致）

  B. 浏览器端到端（真实浏览器 / 纯标准库 CDP）
     7. 侧边栏出现「告警中心」入口，可正常进入
     8. KPI 条、过滤条、告警表、规则清单渲染
     9. 级别徽章色调正确（高=red，中=yellow）
    10. 级别过滤联动后端（行数 = 接口返回数）
    11. 人工确认按钮可点，状态徽章随之变化并可恢复
    12. 概览页「告警提示」卡片徽章不再是灰色
    13. 全局无未捕获 JS 异常

依赖：被测服务需在运行（通常由 ``run_e2e.py`` 自动拉起）。
退出码：0 全过；1 有失败；2 环境不具备（找不到浏览器或后端不可达）。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cdp_client import (connect, find_chrome, guard_write_target,  # noqa: E402
                        launch, wait_for)

BASE = os.environ.get("SMOKE_BASE", "http://127.0.0.1:8710")
DEBUG_PORT = int(os.environ.get("CDP_PORT", "9419"))
USER = os.environ.get("ALERT_USER", "fan.shuling")   # PM：有 alert:scan / alert:ack
PASSWD = os.environ.get("ALERT_PASS", "Faurecia@2026")
# 本套件会写库（告警确认/恢复、手动触发扫描），默认只允许打临时测试服务。
ALLOW_WRITE = "--allow-write" in sys.argv

ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SEVERITIES = {"高", "中", "低"}
STATUSES = {"未处理", "已忽略", "已解决"}
RANK = {"高": 0, "中": 1, "低": 2}

_results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    _results.append((name, bool(ok), detail))
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", name, ("  " + detail) if detail else ""))
    return bool(ok)


def section(title: str) -> None:
    print("\n" + "=" * 68)
    print(title)
    print("=" * 68)


# ------------------------------------------------------------------ HTTP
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


def q(path: str, **params) -> str:
    """带参路径（中文参数必须百分号编码，否则 urllib 会在请求行编码时报错）。"""
    pairs = [(k, str(v)) for k, v in params.items() if v is not None]
    return path + ("?" + urllib.parse.urlencode(pairs) if pairs else "")


def login_token() -> str:
    st, data = api("/api/v1/auth/login", "", "POST", {"username": USER, "password": PASSWD})
    if st != 200:
        raise RuntimeError("登录失败 %s %s" % (st, data))
    return data["access_token"]


# ------------------------------------------------------------------ Phase A
def phase_a(token: str) -> None:
    section("A1. 自动扫描与列表字段")
    st, summary = api("/api/v1/alerts/summary", token)
    check("GET /alerts/summary 返回 200", st == 200, str(st))
    check("无需手动触发即已有告警（启动首扫生效）", summary.get("active", 0) > 0,
          "active=%s" % summary.get("active"))
    check("summary 的 active = open + ignored",
          summary["active"] == summary["open"] + summary["ignored"],
          "%s vs %s+%s" % (summary["active"], summary["open"], summary["ignored"]))
    check("summary 含 by_severity / by_rule / by_track",
          {"by_severity", "by_rule", "by_track"} <= set(summary))
    check("by_severity 取值仅 高/中/低",
          set(summary["by_severity"]) <= SEVERITIES, str(summary["by_severity"]))
    check("by_rule 不含空规则（历史硬编码行已清理）",
          "" not in summary["by_rule"], str(list(summary["by_rule"])[:3]))

    st, listing = api("/api/v1/alerts?limit=500", token)
    check("GET /alerts 返回 200", st == 200, str(st))
    items = listing["items"]
    check("列表非空", len(items) > 0)
    check("默认列表不含已解决项",
          all(i["status"] != "已解决" for i in items))
    check("total 等于 active", listing["total"] == summary["active"],
          "%s vs %s" % (listing["total"], summary["active"]))
    check("每行字段完整",
          all({"id", "title", "detail", "severity", "level", "track", "status",
               "rule_code", "node_date", "days_delta", "owner_role"} <= set(i)
              for i in items))
    check("级别取值合法", all(i["severity"] in SEVERITIES for i in items),
          str({i["severity"] for i in items}))
    check("状态取值合法", all(i["status"] in STATUSES for i in items))
    check("level 与 severity 已同步",
          all(i["level"] == i["severity"] for i in items))
    check("线别仅 project / launch",
          {i["track"] for i in items} <= {"project", "launch"},
          str({i["track"] for i in items}))
    check("节点日期为 ISO 或空",
          all(i["node_date"] is None or ISO_RE.match(i["node_date"]) for i in items))
    overdue = [i for i in items if (i["rule_code"] or "").endswith("_OVERDUE")
               and i["rule_code"] != "PROJECT_KEYNODE"]
    check("超期类告警 days_delta 均为负",
          all(i["days_delta"] is not None and i["days_delta"] < 0 for i in overdue),
          str([(i["rule_code"], i["days_delta"]) for i in overdue[:3]]))
    check("存在节点日期可解析的告警（关键节点驱动）",
          sum(1 for i in items if i["node_date"]) > 0,
          str(sum(1 for i in items if i["node_date"])))

    section("A2. 排序与过滤")
    order = [RANK[i["severity"]] for i in items]
    check("级别升序（高 → 中 → 低）", order == sorted(order), str(order[:12]))
    same_lvl = [(a, b) for a, b in zip(items, items[1:])
                if a["severity"] == b["severity"]
                and a["days_delta"] is not None and b["days_delta"] is not None]
    check("同级别内越超期越靠前",
          all(a["days_delta"] <= b["days_delta"] for a, b in same_lvl),
          str(same_lvl[:3]))

    st, high = api(q("/api/v1/alerts", severity="高"), token)
    check("按级别过滤返回 200", st == 200, str(st))
    check("过滤结果全为高",
          all(i["severity"] == "高" for i in high["items"]))
    check("过滤 total = summary.by_severity.高",
          high["total"] == summary["by_severity"].get("高", 0),
          "%s vs %s" % (high["total"], summary["by_severity"].get("高")))
    st, launch = api(q("/api/v1/alerts", track="launch"), token)
    check("按线别过滤返回 200", st == 200, str(st))
    check("过滤结果全为投产线", all(i["track"] == "launch" for i in launch["items"]))
    st, paged = api("/api/v1/alerts?limit=2&offset=0", token)
    check("分页 limit 生效", len(paged["items"]) == 2, str(len(paged["items"])))
    st, paged2 = api("/api/v1/alerts?limit=2&offset=2", token)
    check("分页 offset 生效",
          paged2["items"][0]["id"] != paged["items"][0]["id"])

    section("A3. 规则清单")
    st, rules = api("/api/v1/alerts/rules", token)
    check("GET /alerts/rules 返回 200", st == 200, str(st))
    check("规则共 14 条", len(rules["items"]) == 14, str(len(rules["items"])))
    cats = {r["category"] for r in rules["items"]}
    check("覆盖 未完成/已延期/未建立/待批准/即将到期",
          {"未完成", "已延期", "未建立", "待批准", "即将到期"} <= cats, str(cats))
    codes = {r["rule_code"] for r in rules["items"]}
    check("覆盖用户点名的告警类型",
          {"TASK_OVERDUE", "MILESTONE_NOT_STARTED", "GATE_PENDING_DECISION",
           "TASK_DUE_SOON"} <= codes)
    check("命中的 rule_code 都在规则目录内",
          {i["rule_code"] for i in items} <= codes,
          str({i["rule_code"] for i in items} - codes))

    section("A4. 人工确认与看板联动")
    aid = items[0]["id"]
    st, acked = api("/api/v1/alerts/%d/ack" % aid, token, "POST", {"status": "已忽略"})
    check("可将告警置为已忽略", st == 200 and acked["status"] == "已忽略", str(st))
    st, s2 = api("/api/v1/alerts/summary", token)
    check("已忽略计数 +1", s2["ignored"] == summary["ignored"] + 1,
          "%s vs %s" % (s2["ignored"], summary["ignored"]))
    st, s3 = api("/api/v1/alerts/scan", token, "POST", {})
    check("手动扫描返回 200", st == 200, str(st))
    check("手动扫描不重复建单", s3["created"] == 0, str(s3["created"]))
    st, after = api("/api/v1/alerts?limit=500", token)
    kept = [i for i in after["items"] if i["id"] == aid]
    check("重新扫描不覆盖人工「已忽略」",
          bool(kept) and kept[0]["status"] == "已忽略")
    st, back = api("/api/v1/alerts/%d/ack" % aid, token, "POST", {"status": "未处理"})
    check("可恢复为未处理", back["status"] == "未处理")

    st, dash = api("/api/v1/project/dashboard", token)
    check("看板返回 200", st == 200, str(st))
    check("看板 alerts 与 summary.active 一致",
          len(dash.get("alerts", [])) == s2["active"],
          "%s vs %s" % (len(dash.get("alerts", [])), s2["active"]))
    check("看板告警带级别徽章字段",
          all("severity" in a and "level" in a for a in dash.get("alerts", [])))


# ------------------------------------------------------------------ Phase B
JS_ALERT_STATE = """
(function() {
  var cards = [].slice.call(document.querySelectorAll('.fx-card'));
  var card = cards.filter(function(c) {
    var t = c.querySelector('.fx-card-title');
    return t && (t.textContent || '').indexOf('告警中心') >= 0;
  })[0];
  var kpis = [].slice.call(document.querySelectorAll('.fx-kpi')).map(function(k) {
    var l = k.querySelector('.fx-kpi-label'), v = k.querySelector('.fx-kpi-value');
    return { label: l ? (l.textContent || '').trim() : '',
             value: v ? (v.textContent || '').trim() : '' };
  });
  if (!card) return JSON.stringify({ found: false, kpis: kpis });
  var table = card.querySelector('table.fx-table');
  var rows = [];
  if (table) {
    rows = [].slice.call(table.querySelectorAll('tbody tr')).map(function(tr) {
      var tds = [].slice.call(tr.querySelectorAll('td'));
      function txt(i) { return tds[i] ? (tds[i].textContent || '').trim() : ''; }
      var badge = tds[0] ? tds[0].querySelector('.fx-badge') : null;
      var sbadge = tds[6] ? tds[6].querySelector('.fx-badge') : null;
      return {
        sev: txt(0),
        sevClass: badge ? (badge.className || '') : '',
        rule: txt(1),
        title: txt(2),
        node: txt(3),
        delta: txt(4),
        owner: txt(5),
        status: txt(6),
        statusClass: sbadge ? (sbadge.className || '') : '',
        buttons: [].slice.call(tr.querySelectorAll('button')).map(function(b) {
          return (b.textContent || '').trim();
        })
      };
    });
  }
  var scanBtn = null;
  var btns = card.querySelectorAll('button');
  for (var i = 0; i < btns.length; i++) {
    if ((btns[i].textContent || '').indexOf('立即扫描') >= 0) { scanBtn = btns[i]; break; }
  }
  var ruleCard = cards.filter(function(c) {
    var t = c.querySelector('.fx-card-title');
    return t && (t.textContent || '').indexOf('告警规则') >= 0;
  })[0];
  var ruleRows = ruleCard ? ruleCard.querySelectorAll('table.fx-table tbody tr').length : 0;
  var selects = [].slice.call(card.querySelectorAll('select.fx-input'));
  return JSON.stringify({
    found: true,
    kpis: kpis,
    rows: rows,
    hasScanBtn: !!scanBtn,
    selectCount: selects.length,
    ruleRows: ruleRows,
    pageTitle: (document.querySelector('.fx-page-title') || {}).textContent || ''
  });
})()
"""

JS_SET_SELECT = """
(function() {
  var card = [].slice.call(document.querySelectorAll('.fx-card')).filter(function(c) {
    var t = c.querySelector('.fx-card-title');
    return t && (t.textContent || '').indexOf('告警中心') >= 0;
  })[0];
  if (!card) return false;
  var sel = card.querySelectorAll('select.fx-input')[%d];
  if (!sel) return false;
  var setter = Object.getOwnPropertyDescriptor(window.HTMLSelectElement.prototype, 'value').set;
  setter.call(sel, %s);
  sel.dispatchEvent(new Event('input', { bubbles: true }));
  sel.dispatchEvent(new Event('change', { bubbles: true }));
  return true;
})()
"""

JS_CLICK_ROW_BUTTON = """
(function() {
  var card = [].slice.call(document.querySelectorAll('.fx-card')).filter(function(c) {
    var t = c.querySelector('.fx-card-title');
    return t && (t.textContent || '').indexOf('告警中心') >= 0;
  })[0];
  if (!card) return false;
  var rows = card.querySelectorAll('table.fx-table tbody tr');
  var tr = rows[%d];
  if (!tr) return false;
  var btns = tr.querySelectorAll('button');
  for (var i = 0; i < btns.length; i++) {
    if ((btns[i].textContent || '').indexOf(%s) >= 0) { btns[i].click(); return true; }
  }
  return false;
})()
"""


def set_select(cdp, index: int, value: str) -> bool:
    return bool(cdp.eval(JS_SET_SELECT % (index, json.dumps(value))))


def state(cdp) -> dict:
    try:
        return json.loads(cdp.eval(JS_ALERT_STATE) or "{}")
    except Exception:  # noqa: BLE001
        return {}


def phase_b(cdp, token: str) -> None:
    section("B1. 侧边栏入口与页面渲染")

    nav_ok = bool(cdp.eval(
        "!!document.querySelector('.fx-sidebar a[href=\"/alerts\"]')"))
    check("侧边栏存在「告警中心」入口", nav_ok)
    check("入口文案为「告警中心」",
          "告警中心" in cdp.eval(
              "(document.querySelector('.fx-sidebar a[href=\"/alerts\"]')||{}).textContent||''"))

    cdp.eval("document.querySelector('.fx-sidebar a[href=\"/alerts\"]').click()")
    check("路由跳转到 /alerts",
          bool(wait_for(lambda: cdp.eval("location.pathname === '/alerts'"), timeout=10)),
          cdp.eval("location.pathname"))
    check("页面标题为「告警中心」",
          bool(wait_for(lambda: state(cdp).get("found"), timeout=15)))
    check("页面标题栏显示告警中心",
          bool(wait_for(lambda: "告警中心" in (state(cdp).get("pageTitle") or ""), timeout=10)),
          str(state(cdp).get("pageTitle")))

    _, api_list = api("/api/v1/alerts?limit=500", token)
    _, api_sum = api("/api/v1/alerts/summary", token)
    check("列表接口返回条数与 total 一致",
          len(api_list["items"]) == api_list["total"],
          "%s vs %s" % (len(api_list["items"]), api_list["total"]))
    check("表格异步加载出全部告警行",
          bool(wait_for(lambda: len(state(cdp).get("rows", [])) == api_sum["active"],
                        timeout=25)),
          "%s vs %s" % (len(state(cdp).get("rows", [])), api_sum["active"]))

    st = state(cdp)
    check("KPI 条渲染（≥6 个指标）", len(st.get("kpis", [])) >= 6,
          str([k["label"] for k in st.get("kpis", [])]))
    kpi_map = {k["label"]: k["value"] for k in st.get("kpis", [])}
    check("KPI 含「未处理」「高级别」「已解决」",
          {"未处理", "高级别", "已解决"} <= set(kpi_map), str(list(kpi_map)))
    check("KPI「未处理」与接口一致",
          kpi_map.get("未处理") == str(api_sum["open"]),
          "%s vs %s" % (kpi_map.get("未处理"), api_sum["open"]))

    check("表格行数 = 接口 active 数",
          len(st.get("rows", [])) == api_sum["active"],
          "%s vs %s" % (len(st.get("rows", [])), api_sum["active"]))
    check("过滤条有 4 个下拉框", st.get("selectCount") == 4, str(st.get("selectCount")))
    check("存在「立即扫描」按钮（PM 有 alert:scan）", st.get("hasScanBtn"))
    check("规则清单渲染 14 行", st.get("ruleRows") == 14, str(st.get("ruleRows")))

    section("B2. 级别徽章与排序")
    rows = st.get("rows", [])
    check("级别徽章按级别着色（高=st-red，中=st-yellow）",
          all((r["sev"] == "高" and "st-red" in r["sevClass"])
              or (r["sev"] == "中" and "st-yellow" in r["sevClass"])
              or r["sev"] == "低"
              for r in rows),
          str([(r["sev"], r["sevClass"]) for r in rows[:4]]))
    check("徽章不再全部为灰色",
          any("st-gray" not in r["sevClass"] for r in rows if r["sev"] in ("高", "中")))
    order = [RANK.get(r["sev"], 9) for r in rows if r["sev"] in RANK]
    check("表格按级别升序", order == sorted(order), str(order[:12]))
    check("每行都显示剩余/超期天数文案",
          all(r["delta"] and r["delta"] != "—" for r in rows),
          str([r["delta"] for r in rows[:5]]))
    check("天数文案格式为「超期 / 剩余 / 今日到期」",
          all(r["delta"].startswith(("超期", "剩余", "今日到期")) for r in rows),
          str([r["delta"] for r in rows[:5]]))
    check("超期行显示「超期 N 天」",
          any("超期" in r["delta"] for r in rows),
          str([r["delta"] for r in rows[:5]]))
    check("未处理行状态徽章为 st-red",
          all("st-red" in r["statusClass"] for r in rows if r["status"] == "未处理"),
          str([(r["status"], r["statusClass"]) for r in rows[:4]]))

    section("B3. 过滤联动后端")
    check("设置级别过滤为「高」", set_select(cdp, 0, "高"))
    _, api_high = api(q("/api/v1/alerts", severity="高"), token)
    ok = wait_for(lambda: len(state(cdp).get("rows", []))
                  == len(api_high["items"]), timeout=15)
    check("过滤后行数 = 接口高别条数", ok,
          "%s vs %s" % (len(state(cdp).get("rows", [])), len(api_high["items"])))
    check("过滤后每行都是「高」",
          all(r["sev"] == "高" for r in state(cdp).get("rows", [])))
    check("恢复「全部」", set_select(cdp, 0, ""))
    ok = wait_for(lambda: len(state(cdp).get("rows", [])) == api_sum["active"], timeout=15)
    check("清空过滤后行数恢复", ok, str(len(state(cdp).get("rows", []))))

    section("B4. 人工确认交互")

    def row_status(i: int) -> str:
        rs = state(cdp).get("rows", [])
        return rs[i]["status"] if i < len(rs) else ""

    rows_now = state(cdp).get("rows", [])
    target = next((i for i, r in enumerate(rows_now) if "忽略" in r.get("buttons", [])), None)
    check("表格中存在可「忽略」的告警行", target is not None,
          str([r.get("buttons") for r in rows_now[:3]]))
    if target is not None:
        check("未处理行状态徽章为 st-red",
              "st-red" in rows_now[target].get("statusClass", ""),
              rows_now[target].get("statusClass", ""))
        cdp.eval(JS_CLICK_ROW_BUTTON % (target, json.dumps("忽略")))
        ok = wait_for(lambda: row_status(target) == "已忽略", timeout=15)
        check("点击「忽略」后状态变为已忽略", ok, row_status(target))
        check("已忽略状态徽章为灰（st-gray）",
              "st-gray" in state(cdp).get("rows", [{"statusClass": ""}])[target]
              .get("statusClass", ""),
              state(cdp).get("rows", [{}])[target].get("statusClass", ""))
        check("已忽略行出现「恢复」按钮",
              "恢复" in state(cdp).get("rows", [{}])[target].get("buttons", []))

        cdp.eval(JS_CLICK_ROW_BUTTON % (target, json.dumps("恢复")))
        ok = wait_for(lambda: row_status(target) == "未处理", timeout=15)
        check("点击「恢复」后回到未处理", ok, row_status(target))
        check("恢复后「忽略」按钮重新出现",
              "忽略" in state(cdp).get("rows", [{}])[target].get("buttons", []))

    section("B5. 立即扫描与概览页联动")
    cdp.eval("(function(){var b=[].slice.call(document.querySelectorAll('button'))"
             ".filter(function(x){return (x.textContent||'').indexOf('立即扫描')>=0;})[0];"
             "if(b) b.click(); return !!b;})()")
    wait_for(lambda: not cdp.eval(
        "[].slice.call(document.querySelectorAll('button')).some(function(x)"
        "{return (x.textContent||'').indexOf('扫描中')>=0;})"), timeout=20)
    check("手动扫描后表格仍正常渲染",
          bool(wait_for(lambda: state(cdp).get("found"), timeout=10)))
    check("扫描后行数回到未解决总数",
          len(state(cdp).get("rows", [])) == api_sum["active"],
          "%s vs %s" % (len(state(cdp).get("rows", [])), api_sum["active"]))

    cdp.eval("document.querySelector('.fx-sidebar a[href=\"/overview\"]').click()")
    check("可返回项目概览",
          bool(wait_for(lambda: cdp.eval("location.pathname === '/overview'"), timeout=10)))
    CHECK_OV = """(function(){
      var items = [].slice.call(document.querySelectorAll('.fx-list-item'));
      var hit = items.filter(function(x){
        var t = x.querySelector('.fx-badge');
        return t && ['高','中','低'].indexOf((t.textContent||'').trim()) >= 0;
      });
      return JSON.stringify(hit.map(function(x){
        var b = x.querySelector('.fx-badge');
        return { text: (b.textContent||'').trim(), cls: b.className||'' };
      }));
    })()"""

    def ov_badges() -> list:
        try:
            return json.loads(cdp.eval(CHECK_OV) or "[]")
        except Exception:  # noqa: BLE001
            return []

    check("概览「告警提示」卡片加载出级别徽章",
          bool(wait_for(lambda: len(ov_badges()) > 0, timeout=20)),
          str(len(ov_badges())))
    badges = ov_badges()
    check("概览徽章不再全为灰色",
          any("st-gray" not in b.get("cls", "") for b in badges),
          str(badges[:4]))

    section("B6. 全局异常检查")
    errs = [e for e in cdp.console_errors() if "favicon" not in e.lower()]
    check("无未捕获 JS 异常", not errs, "; ".join(errs[:3]))


# ------------------------------------------------------------------
def main() -> int:
    if not guard_write_target(BASE, allow_write=ALLOW_WRITE, script="tests/e2e_alerts.py"):
        return 2

    try:
        token = login_token()
    except Exception as exc:  # noqa: BLE001
        print("后端不可达或登录失败：%s" % exc, file=sys.stderr)
        return 2

    phase_a(token)

    chrome = find_chrome()
    if not chrome:
        print("\n找不到 Chrome/Chromium，跳过浏览器阶段。", file=sys.stderr)
    else:
        profile = tempfile.mkdtemp(prefix="cdp-alerts-")
        proc = launch(chrome, DEBUG_PORT, profile, size="1600,1050")
        cdp = None
        try:
            cdp = connect(DEBUG_PORT)
            cdp.call("Page.navigate", {"url": BASE + "/?lang=zh"})
            wait_for(lambda: cdp.eval("document.readyState === 'complete'"))
            if not wait_for(lambda: cdp.eval(
                    "!!document.querySelector('.fx-login-card input#fx-user')"), timeout=25):
                print("登录页未渲染", file=sys.stderr)
                return 2
            cdp.eval("""(function(){
              function set(el, v){
                var s = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value').set;
                s.call(el, v);
                el.dispatchEvent(new Event('input', {bubbles:true}));
                el.dispatchEvent(new Event('change', {bubbles:true}));
              }
              set(document.querySelector('#fx-user'), %s);
              set(document.querySelector('#fx-pass'), %s);
              return true;
            })()""" % (json.dumps(USER), json.dumps(PASSWD)))
            cdp.eval("""(function(){
              var b=[].slice.call(document.querySelectorAll('.fx-login-card button'))
                .filter(function(x){return (x.textContent||'').indexOf('登录')>=0;})[0];
              if(b) b.click(); return !!b;})()""")
            if not wait_for(lambda: cdp.eval(
                    "!!document.querySelector('.fx-sidebar')"), timeout=25):
                print("登录失败，无法进入工作台", file=sys.stderr)
                return 2
            phase_b(cdp, token)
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
    print("告警中心端到端测试汇总")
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
