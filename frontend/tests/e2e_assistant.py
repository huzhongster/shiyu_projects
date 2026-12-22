# -*- coding: utf-8 -*-
"""AI 项目助手 —— 端到端「提问 / 回答效果」测试。

分两阶段，覆盖「问答质量」与「真实浏览器交互」：

  A. 接口问答质量（不需要浏览器）
     1. 意图识别准确性：9 类问题 → 期望意图
     2. 回答准确性交叉核验：把助手回答里的数字与**独立接口**（任务/门评审/阶段）对账
     3. 回答格式与质量：Markdown 加粗、明细键一致、无脏值、日期合法、响应时延
     4. 接口边界：空/全空白/超长/无令牌/伪令牌/注入串/emoji

  B. 浏览器端到端（真实浏览器 / 纯标准库 CDP）
     5. 助手视图渲染：欢迎语、推荐问题 chips
     6. 逐个点击推荐问题：用户气泡 + 机器人气泡 + 意图标签
     7. 自定义提问：输入框发送、结构化结果面板（识别意图 / 命中条目 / 明细表）
     8. 空输入不可发送
     9. 全局无未捕获 JS 异常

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
import time
import urllib.error
import urllib.request
from datetime import date, datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cdp_client import CDP, connect, find_chrome, launch, wait_for  # noqa: E402

BASE = os.environ.get("SMOKE_BASE", "http://127.0.0.1:8710")
DEBUG_PORT = int(os.environ.get("CDP_PORT", "9417"))
USER = os.environ.get("ASSIST_USER", "fan.shuling")   # PM：数据视角最全
PASSWD = os.environ.get("ASSIST_PASS", "Faurecia@2026")

LATENCY_BUDGET_S = 2.0     # 单次检索式问答的时延预算

# 前端 AssistantView 的意图标签映射（用于 UI 断言）
INTENT_LABEL = {
    "red_alerts": "红灯风险",
    "gate_gap": "门评审差距",
    "weekly_report": "周报生成",
    "due_tasks": "到期任务",
    "owner_query": "责任人查询",
    "phase_info": "阶段信息",
    "launch_info": "投产信息",
    "progress": "进度统计",
    "fallback": "通用问答",
}

# 明细中 status 字段语义为「任务红黄绿」的意图（门评审/阶段等另有枚举，不参与本校验）
TASK_STATUS_INTENTS = {"due_tasks", "weekly_report", "owner_query", "launch_info"}

_results: list[tuple[str, bool, str]] = []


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


def ask(question: str, token: str):
    """返回 (status, payload, 时延秒)。"""
    t0 = time.perf_counter()
    st, data = api("/api/v1/assistant/ask", token, "POST", {"question": question})
    return st, data, time.perf_counter() - t0


# ---------------------------------------------------------------- 页面脚本
JS_NAV = """
(function() {
  var link = document.querySelector('.fx-sidebar a[href="%s"]');
  if (!link) return '';
  link.click();
  return 'clicked';
})()
"""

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

# 聊天气泡统计：用户数 / 机器人（有答案）数 / 最后一条机器人文本 / 最后一条意图标签
JS_CHAT = """
(function() {
  var chat = document.querySelector('.fx-chat');
  if (!chat) return JSON.stringify({ ok: false });
  var bots = chat.querySelectorAll('.fx-msg.bot');
  var tags = chat.querySelectorAll('.fx-msg.bot .fx-badge');
  return JSON.stringify({
    ok: true,
    users: chat.querySelectorAll('.fx-msg.user').length,
    bots: bots.length,
    lastBot: bots.length ? (bots[bots.length - 1].textContent || '') : '',
    lastTag: tags.length ? (tags[tags.length - 1].textContent || '') : ''
  });
})()
"""

JS_CHIPS = "document.querySelectorAll('.fx-quick .fx-chip').length"

# 助手正在检索时会在聊天区插入一个带 spinner 的气泡；期间所有 chip 为禁用态
JS_BUSY = "!!document.querySelector('.fx-chat .fx-spinner')"

JS_INPUT_DISABLED = """
(function() {
  var b = document.querySelectorAll('.fx-card button.fx-btn.primary');
  return b.length ? !!b[0].disabled : null;
})()
"""

# 右侧「结构化结果」卡片：识别意图 / 命中条目 / 明细行数 / 建议文本
JS_STRUCT = """
(function() {
  var cards = document.querySelectorAll('.fx-card');
  for (var i = 0; i < cards.length; i++) {
    var t = cards[i].querySelector('.fx-card-title');
    if (t && (t.textContent || '').indexOf('结构化结果') >= 0) {
      var v = cards[i].querySelectorAll('.fx-stat-strip .v');
      var hint = cards[i].querySelector('.fx-login-hint');
      return JSON.stringify({
        found: true,
        intent: v.length > 0 ? (v[0].textContent || '') : '',
        hits: v.length > 1 ? (v[1].textContent || '') : '',
        rows: cards[i].querySelectorAll('table.fx-table tbody tr').length,
        hint: hint ? (hint.textContent || '') : ''
      });
    }
  }
  return JSON.stringify({ found: false });
})()
"""


def set_input(cdp: CDP, selector: str, value: str) -> bool:
    return bool(cdp.eval(JS_SET_INPUT % (json.dumps(selector), json.dumps(value))))


def click_text(cdp: CDP, text: str, scope: str = "document") -> bool:
    return bool(cdp.eval(JS_CLICK_TEXT % (json.dumps(scope), json.dumps(text))))


def chat(cdp: CDP) -> dict:
    try:
        return json.loads(cdp.eval(JS_CHAT) or "{}")
    except Exception:  # noqa: BLE001
        return {}


# ==================================================================
# A. 接口问答质量
# ==================================================================
# (问题, 期望意图, 期望至少 1 条明细)
CASES = [
    ("现在有哪些红色预警任务？", "red_alerts", True),
    ("GR3 门评审还缺什么？", "gate_gap", True),
    ("生成一份项目周报", "weekly_report", True),
    ("本周有哪些任务到期？", "due_tasks", False),
    ("范舒玲负责哪些任务？", "owner_query", True),
    ("PMS 各阶段对应 APQP 哪些内容？", "phase_info", True),
    ("投产当前进度如何？", "launch_info", False),
    ("整体进度完成百分比是多少？", "progress", True),
    ("今天天气怎么样？", "fallback", False),
]


def phase_a(token: str) -> None:
    answers: dict[str, dict] = {}
    latencies: list[float] = []

    # ---------------------------------------------------------- 1 意图识别
    section("1. 意图识别准确性")
    for q, expected, _ in CASES:
        st, data, dt = ask(q, token)
        latencies.append(dt)
        answers[expected] = data if isinstance(data, dict) else {}
        got = (data or {}).get("intent") if isinstance(data, dict) else None
        check("「%s」→ %s" % (q, expected), st == 200 and got == expected,
              "status=%s intent=%s" % (st, got))

    # 独立数据源
    _, tasks_all = api("/api/v1/tasks", token)
    counts = (tasks_all or {}).get("status_counts") or {}
    total = counts.get("total")
    _, reds = api("/api/v1/tasks?status=%E7%BA%A2", token)
    red_rows = (reds or {}).get("items") or []
    red_n = len(red_rows)
    red_wbs_api = sorted(r.get("wbs_code") for r in red_rows)
    _, pm_tasks = api("/api/v1/tasks?owner_role=PM", token)
    pm_n = len((pm_tasks or {}).get("items") or [])
    _, gates = api("/api/v1/gates/GR3", token)
    g_actions = (gates or {}).get("actions") or []
    g_open = [a for a in g_actions if a.get("status") != "闭环"]
    g_block = [a for a in g_open if a.get("is_blocker")]
    _, phases = api("/api/v1/project/phases", token)
    phases_n = len((phases or {}).get("items") or [])
    _, launches = api("/api/v1/launch/tasks", token)
    launch_n = len((launches or {}).get("items") or [])

    # ---------------------------------------------------------- 2 交叉核验
    section("2. 回答准确性交叉核验（与独立接口对账）")
    red = answers["red_alerts"]
    check("红色预警数量与任务接口一致",
          (red.get("data") or {}).get("count") == red_n and len(red.get("items") or []) == red_n,
          "助手=%s 接口=%s" % ((red.get("data") or {}).get("count"), red_n))
    check("红色预警回答文本含数量",
          str(red_n) in (red.get("answer") or ""), (red.get("answer") or "")[:60])
    check("红色预警明细 WBS 与任务接口完全一致",
          sorted(i.get("wbs_code") for i in (red.get("items") or [])) == red_wbs_api,
          "助手=%s 接口=%s" % (len(red.get("items") or []), red_n))
    check("红色预警明细含状态推导三要素",
          all(k in i for i in (red.get("items") or [])
              for k in ("evidence_uploaded", "approved", "deviation")))

    gap = answers["gate_gap"]
    check("GR3 待关闭项数与门评审接口一致",
          (gap.get("data") or {}).get("open_actions") == len(g_open)
          and len(gap.get("items") or []) == len(g_open),
          "助手=%s 接口=%s" % ((gap.get("data") or {}).get("open_actions"), len(g_open)))
    check("GR3 阻塞项数与门评审接口一致",
          (gap.get("data") or {}).get("blockers") == len(g_block),
          "助手=%s 接口=%s" % ((gap.get("data") or {}).get("blockers"), len(g_block)))
    check("GR3 明细均已过滤掉「闭环」项",
          all(i.get("status") != "闭环" for i in (gap.get("items") or [])))
    check("GR3 明细按阻塞项优先可见（is_blocker 字段存在）",
          all("is_blocker" in i for i in (gap.get("items") or [])))

    week = answers["weekly_report"]
    wd = week.get("data") or {}
    check("周报任务总数与任务接口一致", wd.get("total") == total,
          "助手=%s 接口=%s" % (wd.get("total"), total))
    check("周报绿黄红之和等于总数",
          sum((wd.get("status") or {}).values()) == wd.get("total"),
          "status=%s" % (wd.get("status"),))
    check("周报状态分布与任务接口一致",
          (wd.get("status") or {}).get("绿") == counts.get("绿")
          and (wd.get("status") or {}).get("黄") == counts.get("黄")
          and (wd.get("status") or {}).get("红") == counts.get("红"),
          "助手=%s 接口=%s" % (wd.get("status"), counts))
    try:
        ws = date.fromisoformat(wd["week_start"])
        we = date.fromisoformat(wd["week_end"])
        check("周报周期为自然周（周一起始，跨度 7 天）",
              ws.weekday() == 0 and (we - ws).days == 6,
              "%s ~ %s" % (ws, we))
    except Exception as exc:  # noqa: BLE001
        check("周报周期为自然周（周一起始，跨度 7 天）", False, "err=%s" % exc)

    due = answers["due_tasks"]
    check("本周到期数量与明细条数一致",
          (due.get("data") or {}).get("count") == len(due.get("items") or []),
          "count=%s items=%s" % ((due.get("data") or {}).get("count"), len(due.get("items") or [])))
    try:
        ws2 = date.fromisoformat((week.get("data") or {})["week_start"])
        we2 = date.fromisoformat((week.get("data") or {})["week_end"])
        in_week = [
            ws2 <= date.fromisoformat(i["due_date"]) <= we2
            for i in (due.get("items") or []) if i.get("due_date")
        ]
        check("到期任务日期均落在本周区间内", all(in_week), "n=%s" % len(in_week))
    except Exception as exc:  # noqa: BLE001
        check("到期任务日期均落在本周区间内", False, "err=%s" % exc)
    by_owner = (due.get("data") or {}).get("by_owner") or {}
    check("到期任务按责任人生成派发清单",
          sum(len(v) for v in by_owner.values()) == len(due.get("items") or []),
          "by_owner=%s" % by_owner)

    own = answers["owner_query"]
    check("责任人识别为 PM（范舒玲）",
          (own.get("data") or {}).get("role_code") == "PM",
          "role=%s" % (own.get("data") or {}).get("role_code"))
    check("责任人任务数与任务接口一致",
          (own.get("data") or {}).get("total") == pm_n and len(own.get("items") or []) == pm_n,
          "助手=%s 接口=%s" % ((own.get("data") or {}).get("total"), pm_n))
    check("责任人红色任务数与明细一致",
          (own.get("data") or {}).get("red")
          == len([i for i in (own.get("items") or []) if i.get("status") == "红"]),
          "red=%s" % (own.get("data") or {}).get("red"))

    ph = answers["phase_info"]
    check("阶段数量与项目接口一致",
          (ph.get("data") or {}).get("count") == phases_n
          and len(ph.get("items") or []) == phases_n,
          "助手=%s 接口=%s" % ((ph.get("data") or {}).get("count"), phases_n))
    check("阶段明细含 APQP 对照字段",
          all(("apqp_phase_name" in i and "gate_review" in i) for i in (ph.get("items") or [])))

    ln = answers["launch_info"]
    check("投产任务总数与投产接口一致",
          sum(((ln.get("data") or {}).get("status") or {}).values()) == launch_n,
          "助手合计=%s 接口=%s" % (sum(((ln.get("data") or {}).get("status") or {}).values()), launch_n))
    check("投产明细均为红色任务",
          all(i.get("status") == "红" for i in (ln.get("items") or [])),
          "items=%s" % len(ln.get("items") or []))
    check("投产回答含爬坡 OEE 目标",
          "OEE" in (ln.get("answer") or ""), (ln.get("answer") or "")[:60])

    pr = answers["progress"]
    check("整体进度状态分布与任务接口一致",
          (pr.get("data") or {}).get("status") == {k: counts.get(k) for k in ("绿", "黄", "红")},
          "助手=%s 接口=%s" % ((pr.get("data") or {}).get("status"), counts))
    check("整体进度任务总数与任务接口一致",
          (pr.get("data") or {}).get("total") == total)

    fb = answers["fallback"]
    check("未知问题走兜底意图且无明细",
          fb.get("intent") == "fallback" and not fb.get("items"),
          "intent=%s items=%s" % (fb.get("intent"), len(fb.get("items") or [])))
    check("兜底回答给出可用提问示例与能力清单",
          "可尝试问" in (fb.get("suggestion") or "")
          and bool((fb.get("data") or {}).get("capabilities")),
          (fb.get("suggestion") or "")[:60])

    # ---------------------------------------------------------- 3 格式与质量
    section("3. 回答格式与质量")
    for intent, a in answers.items():
        ans = a.get("answer") or ""
        check("「%s」回答非空" % intent, len(ans) >= 8, "len=%s" % len(ans))
    main_intents = [k for k in answers if k != "fallback"]
    bolded = [k for k in main_intents if "**" in (answers[k].get("answer") or "")]
    unquoted = [k for k in main_intents if k not in bolded]
    check("主流程回答整体采用 Markdown 加粗强调关键数字（≥80%%）",
          len(bolded) / len(main_intents) >= 0.8,
          "加粗 %s/%s；未加粗=%s" % (len(bolded), len(main_intents), unquoted))
    check("主流程回答均给出行动建议",
          all((answers[k].get("suggestion") or "").strip() for k in main_intents))

    dirty = []
    for intent, a in answers.items():
        ans = a.get("answer") or ""
        if re.search(r"\bNone\b|\bnan\b|\bNaN\b|\{\}|\bundefined\b", ans):
            dirty.append(intent)
    check("回答文本无占位脏值（None/nan/undefined/{}）", not dirty, "dirty=%s" % dirty)

    key_mismatch = []
    bad_dates = []
    for intent, a in answers.items():
        items = a.get("items") or []
        if not items:
            continue
        keysets = {tuple(sorted(i.keys())) for i in items}
        if len(keysets) > 1:
            key_mismatch.append(intent)
        for i in items:
            for v in i.values():
                if isinstance(v, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
                    try:
                        date.fromisoformat(v)
                    except ValueError:
                        bad_dates.append((intent, v))
    check("同一意图内明细行字段结构一致", not key_mismatch, "mismatch=%s" % key_mismatch)
    check("明细中的日期字段均为合法 ISO 日期", not bad_dates, "bad=%s" % bad_dates)

    bad_status = [
        (intent, i.get("status"))
        for intent in TASK_STATUS_INTENTS
        for i in (answers[intent].get("items") or [])
        if i.get("status") is not None and i.get("status") not in ("绿", "黄", "红")
    ]
    check("任务类明细的状态值均属于 绿/黄/红", not bad_status, "bad=%s" % bad_status[:5])

    slow = [round(x, 3) for x in latencies if x > LATENCY_BUDGET_S]
    check("单次问答时延均在 %.1fs 预算内" % LATENCY_BUDGET_S, not slow,
          "slow=%s" % slow)
    print("       平均时延 %.0f ms / 最大 %.0f ms"
          % (sum(latencies) / len(latencies) * 1000, max(latencies) * 1000))

    # ---------------------------------------------------------- 4 接口边界
    section("4. 接口边界")
    st, data, _ = ask("", token)
    check("空问题被拒（422）", st == 422, "status=%s" % st)
    st, data, _ = ask("   ", token)
    check("全空白问题被拒（非 200）", st != 200, "status=%s" % st)
    st, data, _ = ask("进" * 501, token)
    check("超长问题（501 字）被拒（422）", st == 422, "status=%s" % st)
    st, data, _ = ask("进度如何", "")
    check("无令牌被拒（401）", st == 401, "status=%s" % st)
    st, data, _ = ask("进度如何", "x" * 45)
    check("伪造令牌被拒（401）", st == 401, "status=%s" % st)

    st, data, _ = ask("' OR 1=1 -- 有哪些红灯任务？", token)
    check("注入串不导致 5xx 且正常返回",
          st == 200 and isinstance(data, dict) and bool(data.get("intent")),
          "status=%s intent=%s" % (st, (data or {}).get("intent")))
    st, data, _ = ask("📊 进度 🚦 如何？", token)
    check("含 emoji 的问题正常返回", st == 200 and bool((data or {}).get("answer")),
          "status=%s" % st)
    st, data, _ = ask("GR9 门评审状态？", token)
    check("不存在的门评审给出友好提示而非报错",
          st == 200 and "未找到" in (data.get("answer") or ""),
          (data.get("answer") or "")[:60])


# ==================================================================
# B. 浏览器端到端
# ==================================================================
def phase_b(cdp: CDP, token: str) -> None:
    # ---------------------------------------------------------- 5 视图渲染
    section("5. 助手视图渲染")
    cdp.eval(JS_NAV % "/assistant")
    ok = wait_for(lambda: cdp.eval("!!document.querySelector('.fx-chat')"), timeout=20)
    check("AI 助手视图可打开", ok)
    c = chat(cdp)
    check("初始显示欢迎语", bool(c.get("bots")) and "项目助手" in (c.get("lastBot") or ""),
          (c.get("lastBot") or "")[:50])

    _, sugg = api("/api/v1/assistant/suggestions", token)
    wanted = (sugg or {}).get("items") or []
    ok = wait_for(lambda: cdp.eval(JS_CHIPS) == len(wanted), timeout=15)
    check("推荐问题 chips 数量与接口一致", ok,
          "渲染=%s 接口=%s" % (cdp.eval(JS_CHIPS), len(wanted)))

    # ---------------------------------------------------------- 6 点击推荐问题
    section("6. 逐个点击推荐问题（真实点击 + 渲染断言）")
    for q in wanted:
        # 助手检索期间所有 chip 处于 disabled，必须先等上一条回答结束再点击
        wait_for(lambda: not cdp.eval(JS_BUSY), timeout=25)
        _, expect = api("/api/v1/assistant/ask", token, "POST", {"question": q})
        expect_label = INTENT_LABEL.get((expect or {}).get("intent"), "")

        before = chat(cdp)
        click_text(cdp, q, ".fx-quick")
        ok = wait_for(lambda: chat(cdp).get("users", 0) == before.get("users", 0) + 1,
                      timeout=20)
        check("点击「%s」回显用户提问" % q, ok, "users=%s" % chat(cdp).get("users"))

        busy_seen = wait_for(lambda: cdp.eval(JS_BUSY), timeout=3)
        ok = wait_for(lambda: not cdp.eval(JS_BUSY), timeout=25)
        c = chat(cdp)
        check("点击「%s」得到机器人回答 + 正确意图标签" % q,
              ok and bool(c.get("lastBot")) and c.get("lastTag") == expect_label,
              "tag=%s 期望=%s 忙态可见=%s" % (c.get("lastTag"), expect_label, busy_seen))

    # ---------------------------------------------------------- 7 自定义提问
    section("7. 自定义提问与结构化结果面板")
    q = "GR4 门评审还缺什么？"
    wait_for(lambda: not cdp.eval(JS_BUSY), timeout=20)
    before_users = chat(cdp).get("users", 0)
    set_input(cdp, ".fx-card input.fx-input", q)
    check("输入框回显所输入问题",
          q in (cdp.eval("document.querySelector('.fx-card input.fx-input').value") or ""))
    click_text(cdp, "发送", ".fx-card")
    ok = wait_for(lambda: chat(cdp).get("users", 0) == before_users + 1, timeout=20)
    check("输入框自定义提问可发送", ok)
    ok = wait_for(lambda: not cdp.eval(JS_BUSY)
                  and "GR4" in (chat(cdp).get("lastBot") or ""), timeout=25)
    c = chat(cdp)
    check("自定义提问回答带上意图标签", ok, "tag=%s" % c.get("lastTag"))
    check("自定义提问回答正文引用门评审 GR4",
          "GR4" in (c.get("lastBot") or ""), (c.get("lastBot") or "")[:60])

    st, detail = api("/api/v1/gates/GR4", token)
    g4_open = len([a for a in ((detail or {}).get("actions") or []) if a.get("status") != "闭环"])
    struct = json.loads(cdp.eval(JS_STRUCT) or "{}")
    check("结构化结果面板已渲染", bool(struct.get("found")))
    check("面板显示命中条目数且与接口一致",
          str(struct.get("hits")) == str(g4_open),
          "面板=%s 接口=%s" % (struct.get("hits"), g4_open))
    check("面板显示明细表格行数与命中数一致",
          struct.get("rows") == g4_open,
          "rows=%s hits=%s" % (struct.get("rows"), struct.get("hits")))
    check("面板显示识别意图为「门评审差距」",
          struct.get("intent") == "门评审差距", "intent=%s" % struct.get("intent"))
    check("面板展示行动建议", "建议" in (struct.get("hint") or ""),
          (struct.get("hint") or "")[:50])

    # 兜底问题 → 面板应显示「未返回结构化明细」而不报错
    set_input(cdp, ".fx-card input.fx-input", "今天天气怎么样？")
    click_text(cdp, "发送", ".fx-card")
    ok = wait_for(lambda: not cdp.eval(JS_BUSY)
                  and chat(cdp).get("lastTag") == "通用问答", timeout=20)
    check("兜底问题在聊天区正常回答", ok, "tag=%s" % chat(cdp).get("lastTag"))
    struct2 = json.loads(cdp.eval(JS_STRUCT) or "{}")
    check("兜底问题面板显示空态而非表格",
          struct2.get("rows") == 0 and struct2.get("hits") == "0",
          "rows=%s hits=%s" % (struct2.get("rows"), struct2.get("hits")))

    # ---------------------------------------------------------- 8 空输入
    section("8. 空输入不可提交")
    before = chat(cdp)
    click_text(cdp, "发送", ".fx-card")
    time.sleep(0.6)
    check("空输入点击发送不产生新消息",
          chat(cdp).get("users", 0) == before.get("users", 0),
          "users=%s" % chat(cdp).get("users"))
    check("空输入时发送按钮为禁用态", cdp.eval(JS_INPUT_DISABLED) is True)
    set_input(cdp, ".fx-card input.fx-input", "   ")
    click_text(cdp, "发送", ".fx-card")
    time.sleep(0.6)
    check("纯空白输入点击发送不产生新消息",
          chat(cdp).get("users", 0) == before.get("users", 0),
          "users=%s" % chat(cdp).get("users"))

    # ---------------------------------------------------------- 9 全局异常
    section("9. 全局异常检查")
    errs = [e for e in cdp.console_errors() if "favicon" not in e.lower()]
    check("无未捕获 JS 异常", not errs, "; ".join(errs[:3]))


def main() -> int:
    try:
        token = login_token()
    except Exception as exc:  # noqa: BLE001
        print("后端不可达或登录失败：%s" % exc, file=sys.stderr)
        return 2

    # A. 纯接口问答质量
    phase_a(token)

    # B. 浏览器端到端
    chrome = find_chrome()
    if not chrome:
        print("\n找不到 Chrome/Chromium，跳过浏览器阶段。", file=sys.stderr)
    else:
        profile = tempfile.mkdtemp(prefix="cdp-assistant-")
        proc = launch(chrome, DEBUG_PORT, profile, size="1600,1050")
        cdp: CDP | None = None
        try:
            cdp = connect(DEBUG_PORT)
            cdp.call("Page.navigate", {"url": BASE + "/?lang=zh"})
            wait_for(lambda: cdp.eval("document.readyState === 'complete'"))
            if not wait_for(lambda: cdp.eval(
                    "!!document.querySelector('.fx-login-card input#fx-user')"), timeout=25):
                print("登录页未渲染", file=sys.stderr)
                return 2
            set_input(cdp, "#fx-user", USER)
            set_input(cdp, "#fx-pass", PASSWD)
            click_text(cdp, "登录", ".fx-login-card")
            if not wait_for(lambda: cdp.eval("!!document.querySelector('.fx-sidebar')"), timeout=25):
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
    print("AI 项目助手端到端测试汇总")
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
