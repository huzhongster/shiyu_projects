#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
AI 人效价值分析 — 独立本地 HTML 预览页生成器
=============================================
把 AI 人效接口的真实返回数据内联进一个**单文件 HTML**，产出：

    ai_efficiency_preview.html

特点：
  - 零依赖：不引用任何 CDN / 外部 JS / 字体 / 图片，图表全部用原生 SVG + JS 手绘；
  - 零服务：直接双击或 `file://` 打开即可，无需启动 server.py；
  - 数据为快照：生成时把接口数据固化在 HTML 内，之后不随数据库变化（重新跑本脚本即可刷新）。

页面内容：
  KPI 总览卡 → 人效趋势（日/周/月切换）→ 分析类型分布 → 技能分布
  → 来源构成 → 用户排行 → 人效明细（点击行可下钻该会话溯源）
  → 核算参数 → 口径说明

用法：
    python gen_ai_efficiency_preview.py                 # 默认近 30 天
    python gen_ai_efficiency_preview.py --days 90
    python gen_ai_efficiency_preview.py --days 90 -o /tmp/preview.html
    python gen_ai_efficiency_preview.py --days 90 --open   # 生成后尝试用浏览器打开
"""
from __future__ import annotations

import argparse
import html
import json
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

_PROJECT_ROOT = Path(__file__).resolve().parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from ai_efficiency.repo import (  # noqa: E402
    query_by_dimension,
    query_by_user,
    query_conversation_efficiency,
    query_records,
    query_summary,
    query_timeline,
)
from core.ai_efficiency import describe_config, get_aggregation_dedupe  # noqa: E402

DEFAULT_OUTPUT = _PROJECT_ROOT / "ai_efficiency_preview.html"
DEFAULT_DAYS = 30
MAX_TRACES = 8


# ============================================================
# 1. 采集数据
# ============================================================

def build_payload(days: int = DEFAULT_DAYS, user_id: int | None = None) -> dict[str, Any]:
    """调用 repo 层（与 REST 路由同源）采集一份预览快照。"""
    end = date.today()
    start = end - timedelta(days=max(int(days), 1) - 1)

    payload: dict[str, Any] = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "range": {"start": start.isoformat(), "end": end.isoformat(), "days": int(days)},
        "scope_user_id": user_id,
        "dedupe_tool_under_conversation": bool(get_aggregation_dedupe()),
    }

    summary = query_summary(start, end, user_id)
    payload["summary"] = summary
    payload["currency"] = summary.get("currency") or "CNY"

    payload["timeline"] = {
        g: query_timeline(start, end, user_id, g) for g in ("day", "week", "month")
    }
    payload["by_intent"] = query_by_dimension("intent", start, end, user_id, 20)
    payload["by_skill"] = query_by_dimension("skill", start, end, user_id, 20)
    payload["by_source"] = query_by_dimension("source", start, end, user_id, 20)
    payload["by_user"] = query_by_user(start, end, 20)

    records, total = query_records(start, end, user_id, page=1, page_size=30)
    payload["records"] = records
    payload["records_total"] = total

    # 会话溯源样例：优先挑选「内部含技能调用」的会话，便于展示下钻效果
    traces: dict[str, Any] = {}
    candidates = []
    for rec in records:
        tid = rec.get("thread_id")
        if not tid or rec.get("source_type") != "conversation" or tid in candidates:
            continue
        candidates.append(tid)
        if len(candidates) >= 25:
            break
    fetched = []
    for tid in candidates:
        try:
            t = query_conversation_efficiency(tid, user_id)
        except Exception:  # noqa: BLE001
            continue
        fetched.append((len(t.get("by_skill") or []), float(t.get("total_saved_hours") or 0), tid, t))
    fetched.sort(key=lambda x: (-x[0], -x[1]))
    for _n, _h, tid, t in fetched[:MAX_TRACES]:
        traces[tid] = t
    payload["traces"] = traces

    payload["config"] = describe_config()
    return payload


# ============================================================
# 2. HTML 模板（零依赖，图表为原生 SVG + JS）
# ============================================================

_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AI 人效价值分析 · 本地预览</title>
<style>
  :root{
    --bg:#f4f6fb; --card:#ffffff; --ink:#1c2338; --dim:#6b7590; --line:#e6eaf3;
    --brand:#4f46e5; --brand2:#7c8cf8; --ok:#10b981; --warn:#f59e0b; --bad:#ef4444;
    --c1:#4f46e5; --c2:#0ea5e9; --c3:#10b981; --c4:#f59e0b; --c5:#ef4444;
    --c6:#8b5cf6; --c7:#14b8a6; --c8:#f97316;
  }
  *{box-sizing:border-box}
  body{margin:0;background:var(--bg);color:var(--ink);
       font-family:system-ui,-apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
       font-size:14px;line-height:1.5}
  .wrap{max-width:1240px;margin:0 auto;padding:26px 20px 60px}
  header.top{display:flex;flex-wrap:wrap;gap:14px;align-items:flex-end;justify-content:space-between;margin-bottom:20px}
  h1{margin:0;font-size:23px;letter-spacing:.3px}
  h1 .badge{font-size:11px;font-weight:600;color:#fff;background:var(--brand);
            border-radius:20px;padding:3px 9px;vertical-align:middle;margin-left:8px}
  .sub{color:var(--dim);font-size:12.5px;margin-top:5px}
  .meta{display:flex;flex-wrap:wrap;gap:8px}
  .chip{background:var(--card);border:1px solid var(--line);border-radius:20px;
        padding:5px 12px;font-size:12px;color:var(--dim)}
  .chip b{color:var(--ink);font-weight:600}
  .grid{display:grid;gap:16px}
  .kpis{grid-template-columns:repeat(auto-fit,minmax(185px,1fr));margin-bottom:16px}
  .card{background:var(--card);border:1px solid var(--line);border-radius:14px;
        padding:16px 18px;box-shadow:0 1px 2px rgba(28,35,56,.04)}
  .card h2{margin:0 0 4px;font-size:15px}
  .card .hint{color:var(--dim);font-size:12px;margin-bottom:14px}
  .kpi .lab{color:var(--dim);font-size:12.5px;display:flex;align-items:center;gap:6px}
  .kpi .val{font-size:26px;font-weight:700;margin:7px 0 2px;letter-spacing:.4px}
  .kpi .val small{font-size:13px;font-weight:600;color:var(--dim);margin-left:3px}
  .kpi .foot{color:var(--dim);font-size:11.5px}
  .dot{width:8px;height:8px;border-radius:50%;background:var(--brand);display:inline-block}
  .cols2{grid-template-columns:repeat(auto-fit,minmax(400px,1fr))}
  .tabs{display:inline-flex;background:var(--bg);border:1px solid var(--line);
        border-radius:9px;padding:2px;gap:2px}
  .tabs button{border:0;background:transparent;color:var(--dim);font-size:12px;
               padding:5px 13px;border-radius:7px;cursor:pointer;font-family:inherit}
  .tabs button.on{background:var(--card);color:var(--brand);font-weight:600;
                  box-shadow:0 1px 2px rgba(28,35,56,.08)}
  .cardhead{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap}
  .chart{position:relative;width:100%}
  .tip{position:absolute;pointer-events:none;background:#1c2338;color:#fff;font-size:11.5px;
       padding:6px 9px;border-radius:7px;white-space:nowrap;transform:translate(-50%,-118%);
       opacity:0;transition:opacity .12s;z-index:5;line-height:1.45}
  .tip b{color:#a5b4fc}
  .bars{display:grid;gap:9px}
  .bar{display:grid;grid-template-columns:minmax(88px,148px) 1fr 96px;gap:10px;align-items:center}
  .bar .n{font-size:12.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .bar .t{height:9px;background:#eef1f8;border-radius:6px;overflow:hidden}
  .bar .t i{display:block;height:100%;border-radius:6px;background:linear-gradient(90deg,var(--brand),var(--brand2))}
  .bar .v{font-size:12px;text-align:right;color:var(--dim);font-variant-numeric:tabular-nums}
  .bar .v b{color:var(--ink)}
  table{width:100%;border-collapse:collapse;font-size:12.5px}
  th,td{text-align:left;padding:8px 9px;border-bottom:1px solid var(--line);white-space:nowrap}
  th{color:var(--dim);font-weight:600;font-size:11.5px;background:#fafbff;position:sticky;top:0}
  td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
  tbody tr:hover{background:#f8f9ff}
  tr.clickable{cursor:pointer}
  tr.sel{background:#eef0ff !important}
  .tag{font-size:10.5px;padding:1px 7px;border-radius:20px;border:1px solid transparent;font-weight:600}
  .tag.ok{background:#e7f8f1;color:#087a55;border-color:#bdecd9}
  .tag.err{background:#fdecec;color:#a52a2a;border-color:#f7cccc}
  .tag.cap{background:#fff5e5;color:#9a5b00;border-color:#fbe0b3}
  .tag.src{background:#eef0ff;color:#3b34b8;border-color:#d6dbff}
  .scroll{max-height:420px;overflow:auto;border:1px solid var(--line);border-radius:10px}
  .trace{background:#fafbff;border:1px dashed var(--line);border-radius:12px;padding:14px 16px}
  .trace .kv{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;margin-bottom:12px}
  .trace .kv div{font-size:12px;color:var(--dim)}
  .trace .kv b{display:block;font-size:16px;color:var(--ink);margin-top:2px;font-variant-numeric:tabular-nums}
  .notice{background:#fff8ec;border:1px solid #fbe0b3;color:#7c4a00;border-radius:11px;
          padding:12px 15px;font-size:12.5px;margin-top:16px}
  .notice b{color:#5c3600}
  .legend{display:flex;flex-wrap:wrap;gap:14px;font-size:12px;color:var(--dim);margin-top:12px}
  .legend span{display:flex;align-items:center;gap:6px}
  .legend i{width:10px;height:10px;border-radius:3px;display:inline-block}
  footer{color:var(--dim);font-size:11.5px;text-align:center;margin-top:26px;line-height:1.8}
  code{background:#eef1f8;border-radius:4px;padding:1px 5px;font-size:11.5px}
</style>
</head>
<body>
<div class="wrap">
  <header class="top">
    <div>
      <h1>AI 人效价值分析<span class="badge" id="bg-enabled">…</span></h1>
      <div class="sub">把「AI 协作实际耗时」折算为「等效节省的人工工时与价值」· 本地静态预览快照</div>
    </div>
    <div class="meta" id="meta"></div>
  </header>

  <div class="grid kpis" id="kpis"></div>

  <div class="card" style="margin-bottom:16px">
    <div class="cardhead">
      <div>
        <h2>人效趋势</h2>
        <div class="hint">每日/每周/每月等效节省工时与节省价值</div>
      </div>
      <div class="tabs" id="gran">
        <button data-g="day" class="on">按日</button>
        <button data-g="week">按周</button>
        <button data-g="month">按月</button>
      </div>
    </div>
    <div class="chart" id="chart-timeline"></div>
    <div class="legend">
      <span><i style="background:var(--brand)"></i>节省工时（小时）</span>
      <span><i style="background:var(--brand2)"></i>节省价值（元）</span>
    </div>
  </div>

  <div class="grid cols2" style="margin-bottom:16px">
    <div class="card">
      <h2>分析类型分布（intent）</h2>
      <div class="hint">按等效节省工时排序 · 主记录口径（含 conversation / report）</div>
      <div class="bars" id="by-intent"></div>
    </div>
    <div class="card">
      <h2>技能分布（skill）</h2>
      <div class="hint" id="skill-hint">技能调用明细，用于下钻定位价值来源</div>
      <div class="bars" id="by-skill"></div>
    </div>
  </div>

  <div class="grid cols2" style="margin-bottom:16px">
    <div class="card">
      <h2>来源构成（source）</h2>
      <div class="hint">人效事件的产生渠道占比（按节省工时）</div>
      <div id="by-source"></div>
    </div>
    <div class="card">
      <h2>用户人效排行</h2>
      <div class="hint">跨用户视角，正式环境该接口仅管理员可见</div>
      <div class="bars" id="by-user"></div>
    </div>
  </div>

  <div class="card" style="margin-bottom:16px">
    <div class="cardhead">
      <div>
        <h2>会话溯源</h2>
        <div class="hint">点击下表明细中的「会话」行可查看该线程的人效构成</div>
      </div>
    </div>
    <div class="trace" id="trace"><span style="color:var(--dim)">尚未选择会话 —— 点击下方明细表中 source=conversation 的行。</span></div>
  </div>

  <div class="card" style="margin-bottom:16px">
    <div class="cardhead">
      <div>
        <h2>人效明细</h2>
        <div class="hint" id="rec-hint"></div>
      </div>
    </div>
    <div class="scroll">
      <table>
        <thead><tr>
          <th>时间</th><th>来源</th><th>用户</th><th>意图</th><th>技能</th>
          <th class="num">AI 耗时</th><th class="num">系数</th>
          <th class="num">节省工时</th><th class="num">节省价值</th><th>状态</th>
        </tr></thead>
        <tbody id="records"></tbody>
      </table>
    </div>
  </div>

  <div class="card">
    <h2>核算参数</h2>
    <div class="hint">来自 <code>config/ai_efficiency_config.json</code>，修改后热生效且不回溯历史数据</div>
    <div class="meta" id="cfg-summary" style="margin-bottom:16px"></div>
    <div class="grid cols2">
      <div>
        <div style="font-size:12.5px;font-weight:600;margin-bottom:8px">折算系数 · 按分析类型</div>
        <div class="bars" id="cfg-intent"></div>
        <div style="font-size:12.5px;font-weight:600;margin:16px 0 8px">工时单价 · 按分析类型</div>
        <div class="bars" id="cfg-rate"></div>
      </div>
      <div>
        <div style="font-size:12.5px;font-weight:600;margin-bottom:8px">折算系数 · 按技能</div>
        <div class="bars" id="cfg-skill"></div>
      </div>
    </div>
  </div>

  <div class="notice">
    <b>口径说明：</b>等效节省工时 = AI 实际耗时(小时) × 折算系数；节省价值 = 等效节省工时 × 工时单价。
    当 <code>dedupe_tool_under_conversation = true</code> 时，<code>conversation</code> / <code>report</code> 记为主记录计入总量，
    其内部技能调用（<code>skill</code>）<b>仅作为下钻维度，不可与总量相加</b>，避免同一份工时被重复统计。
    标记 <span class="tag cap">封顶</span> 的事件已达到 <code>max_saved_hours</code> 上限。
  </div>

  <footer>
    本页为离线静态快照，不与数据库实时联动；刷新数据请重新执行
    <code>python gen_ai_efficiency_preview.py</code>。<br>
    正式联调请调用 <code>GET /api/ai-efficiency/*</code> 系列接口（需 Bearer JWT）。
  </footer>
</div>

<script>
const DATA = __DATA__;
const CUR = DATA.currency || 'CNY';
const SYM = CUR === 'CNY' ? '¥' : (CUR + ' ');
const PALETTE = ['#4f46e5','#0ea5e9','#10b981','#f59e0b','#ef4444','#8b5cf6','#14b8a6','#f97316'];

const num = (v, d = 2) => (v === null || v === undefined || isNaN(v)) ? '-' :
  Number(v).toLocaleString('zh-CN', {minimumFractionDigits: d, maximumFractionDigits: d});
const int = v => (v === null || v === undefined || isNaN(v)) ? '-' : Number(v).toLocaleString('zh-CN');
const esc = s => String(s === null || s === undefined ? '' : s)
  .replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

// ---------- KPI ----------
function renderKpis() {
  const s = DATA.summary, f = DATA.config || {};
  const cards = [
    ['人效事件数', int(s.total_events), '条', '去重后的主记录条数'],
    ['AI 实际耗时', num(s.total_ai_hours, 1), '小时', 'AI 协作用掉的真实时长'],
    ['等效节省工时', num(s.total_saved_hours, 1), '小时', '折算系数放大后的等效人工工时'],
    ['节省价值', SYM + num(s.total_saved_value, 0), '', '节省工时 × 工时单价'],
    ['平均折算系数', num(s.avg_multiplier, 2), '倍', '节省工时 ÷ AI 实际耗时'],
  ];
  document.getElementById('kpis').innerHTML = cards.map(c => `
    <div class="card kpi">
      <div class="lab"><span class="dot"></span>${esc(c[0])}</div>
      <div class="val">${c[1]}<small>${c[2]}</small></div>
      <div class="foot">${esc(c[3])}</div>
    </div>`).join('');

  const en = DATA.config && DATA.config.enabled;
  const bg = document.getElementById('bg-enabled');
  bg.textContent = en ? '已启用' : '已停用';
  bg.style.background = en ? 'var(--ok)' : 'var(--bad)';

  const r = DATA.range;
  document.getElementById('meta').innerHTML = [
    ['统计区间', r.start + ' ~ ' + r.end],
    ['区间天数', r.days + ' 天'],
    ['币种', CUR],
    ['生成时间', DATA.generated_at],
    ['去重口径', DATA.dedupe_tool_under_conversation ? '开启' : '关闭'],
  ].map(([k, v]) => `<span class="chip">${esc(k)} <b>${esc(v)}</b></span>`).join('');
}

// ---------- 折线图 ----------
let granCurrent = 'day';
function renderTimeline() {
  const rows = (DATA.timeline || {})[granCurrent] || [];
  const host = document.getElementById('chart-timeline');
  if (!rows.length) {
    host.innerHTML = '<div style="color:var(--dim);padding:30px 0;text-align:center">该区间暂无数据</div>';
    return;
  }
  const W = Math.max(host.clientWidth || 900, 320), H = 270;
  const P = {l: 62, r: 20, t: 16, b: 34};
  const iw = Math.max(20, W - P.l - P.r), ih = H - P.t - P.b;
  const vals = rows.map(r => Number(r.saved_hours) || 0);
  const yMax = Math.max(1, Math.max.apply(null, vals)) * 1.18;
  const px = i => P.l + (rows.length === 1 ? iw / 2 : iw * i / (rows.length - 1));
  const py = v => P.t + ih - (v / yMax) * ih;

  let grid = '', ylab = '';
  for (let k = 0; k <= 4; k++) {
    const v = yMax * k / 4, yy = py(v);
    grid += `<line x1="${P.l}" y1="${yy}" x2="${W - P.r}" y2="${yy}" stroke="#eef1f8" stroke-width="1"/>`;
    ylab += `<text x="${P.l - 10}" y="${yy + 4}" text-anchor="end" font-size="11" fill="#6b7590">${num(v, 0)}</text>`;
  }
  const line = rows.map((r, i) => (i ? 'L' : 'M') + px(i) + ',' + py(vals[i])).join(' ');
  const area = line + ` L${px(rows.length - 1)},${P.t + ih} L${px(0)},${P.t + ih} Z`;

  const step = Math.max(1, Math.ceil(rows.length / 8));
  let xlab = '';
  rows.forEach((r, i) => {
    if (i % step === 0 || i === rows.length - 1) {
      let lab = String(r.period || '');
      if (granCurrent === 'day') lab = lab.slice(5);
      xlab += `<text x="${px(i)}" y="${H - 12}" text-anchor="middle" font-size="11" fill="#6b7590">${esc(lab)}</text>`;
    }
  });
  const dots = rows.map((r, i) =>
    `<circle cx="${px(i)}" cy="${py(vals[i])}" r="3" fill="#fff" stroke="#4f46e5" stroke-width="2"/>`).join('');

  host.innerHTML = `
    <svg width="100%" height="${H}" viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet">
      <defs>
        <linearGradient id="ga" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#4f46e5" stop-opacity="0.22"/>
          <stop offset="100%" stop-color="#4f46e5" stop-opacity="0.02"/>
        </linearGradient>
      </defs>
      ${grid}${ylab}
      <path d="${area}" fill="url(#ga)"/>
      <path d="${line}" fill="none" stroke="#4f46e5" stroke-width="2.4" stroke-linejoin="round" stroke-linecap="round"/>
      ${dots}${xlab}
      <line id="hover-line" x1="0" y1="${P.t}" x2="0" y2="${P.t + ih}" stroke="#4f46e5"
            stroke-width="1" stroke-dasharray="3 3" opacity="0"/>
      <rect x="${P.l}" y="${P.t}" width="${iw}" height="${ih}" fill="transparent" id="hover-zone"/>
    </svg>
    <div class="tip" id="tip"></div>`;

  const zone = host.querySelector('#hover-zone');
  const hl = host.querySelector('#hover-line');
  const tip = host.querySelector('#tip');
  const move = ev => {
    const box = host.getBoundingClientRect();
    const scale = W / box.width;
    const mx = (ev.clientX - box.left) * scale;
    let idx = Math.round((mx - P.l) / (iw / Math.max(1, rows.length - 1)));
    idx = Math.max(0, Math.min(rows.length - 1, idx));
    const r = rows[idx];
    hl.setAttribute('x1', px(idx)); hl.setAttribute('x2', px(idx)); hl.setAttribute('opacity', '1');
    tip.style.opacity = '1';
    tip.style.left = (px(idx) / scale) + 'px';
    tip.style.top = (py(Number(r.saved_hours) || 0) / scale) + 'px';
    tip.innerHTML = `<b>${esc(r.period)}</b><br>事件 ${int(r.event_count)} 条<br>` +
      `节省 <b>${num(r.saved_hours, 2)} h</b><br>价值 <b>${SYM}${num(r.saved_value, 0)}</b>`;
  };
  zone.addEventListener('mousemove', move);
  zone.addEventListener('mouseleave', () => {
    hl.setAttribute('opacity', '0'); tip.style.opacity = '0';
  });
}

// ---------- 横向条形 ----------
function hBars(hostId, rows, valueKey, opts) {
  opts = opts || {};
  const host = document.getElementById(hostId);
  if (!rows || !rows.length) {
    host.innerHTML = '<div style="color:var(--dim);font-size:12.5px">暂无数据</div>';
    return;
  }
  const max = Math.max.apply(null, rows.map(r => Number(r[valueKey]) || 0)) || 1;
  const label = opts.label || (r => r.dimension_value);
  host.innerHTML = rows.map((r, i) => {
    const v = Number(r[valueKey]) || 0, pct = Math.max(1.5, v / max * 100);
    const color = opts.solid ? 'linear-gradient(90deg,var(--brand),var(--brand2))'
      : `linear-gradient(90deg,${PALETTE[i % PALETTE.length]},${PALETTE[i % PALETTE.length]}cc)`;
    return `<div class="bar" title="${esc(label(r))} · ${num(v, 2)}">
      <div class="n">${esc(label(r))}</div>
      <div class="t"><i style="width:${pct.toFixed(1)}%;background:${color}"></i></div>
      <div class="v"><b>${num(v, opts.dec === undefined ? 1 : opts.dec)}</b>${opts.unit ? ' ' + opts.unit : ''}</div>
    </div>`;
  }).join('');
}

// ---------- 环形图 ----------
function donut(hostId, rows) {
  const host = document.getElementById(hostId);
  const data = rows.filter(r => (Number(r.saved_hours) || 0) > 0);
  const total = data.reduce((a, r) => a + (Number(r.saved_hours) || 0), 0);
  if (!total) { host.innerHTML = '<div style="color:var(--dim);font-size:12.5px">暂无数据</div>'; return; }
  const R = 58, C = 2 * Math.PI * R;
  let off = 0;
  const arcs = data.map((r, i) => {
    const v = Number(r.saved_hours) || 0, frac = v / total;
    const seg = `<circle cx="90" cy="90" r="${R}" fill="none" stroke="${PALETTE[i % PALETTE.length]}"
      stroke-width="24" stroke-dasharray="${(frac * C).toFixed(2)} ${(C - frac * C).toFixed(2)}"
      stroke-dashoffset="${(-off * C).toFixed(2)}" transform="rotate(-90 90 90)"/>`;
    off += frac;
    return seg;
  }).join('');
  const legend = data.map((r, i) => `
    <div style="display:flex;justify-content:space-between;gap:12px;font-size:12.5px;margin-bottom:7px">
      <span style="display:flex;align-items:center;gap:7px">
        <i style="width:10px;height:10px;border-radius:3px;display:inline-block;background:${PALETTE[i % PALETTE.length]}"></i>
        ${esc(r.dimension_value)}
      </span>
      <span style="color:var(--dim);font-variant-numeric:tabular-nums">
        ${num(r.saved_hours, 1)} h · <b style="color:var(--ink)">${(r.saved_hours / total * 100).toFixed(1)}%</b>
      </span>
    </div>`).join('');
  host.innerHTML = `
    <div style="display:flex;align-items:center;gap:22px;flex-wrap:wrap">
      <div style="position:relative;flex:0 0 auto">
        <svg width="180" height="180" viewBox="0 0 180 180">${arcs}
          <text x="90" y="86" text-anchor="middle" font-size="24" font-weight="700" fill="#1c2338">${num(total, 0)}</text>
          <text x="90" y="106" text-anchor="middle" font-size="11.5" fill="#6b7590">总节省工时 (h)</text>
        </svg>
      </div>
      <div style="flex:1 1 190px;min-width:170px">${legend}</div>
    </div>`;
}

// ---------- 明细表 ----------
const TRACES = DATA.traces || {};
function renderRecords() {
  const rows = DATA.records || [];
  document.getElementById('rec-hint').textContent =
    `本区间共 ${int(DATA.records_total)} 条，按时间倒序展示前 ${rows.length} 条；点击会话行可溯源`;
  document.getElementById('records').innerHTML = rows.map(r => {
    const clickable = r.source_type === 'conversation' && r.thread_id && TRACES[r.thread_id];
    return `<tr class="${clickable ? 'clickable' : ''}" data-tid="${esc(r.thread_id || '')}">
      <td>${esc(String(r.created_at || '').slice(5, 16))}</td>
      <td><span class="tag src">${esc(r.source_type)}</span></td>
      <td>${esc(r.username || '匿名用户')}</td>
      <td>${esc(r.intent || '—')}</td>
      <td>${esc(r.skill_name || '—')}</td>
      <td class="num">${num((Number(r.ai_elapsed_ms) || 0) / 1000, 1)}s</td>
      <td class="num">${num(r.multiplier, 1)}×</td>
      <td class="num"><b>${num(r.saved_hours, 3)}</b></td>
      <td class="num">${SYM}${num(r.saved_value, 2)}</td>
      <td>
        <span class="tag ${r.status === 'ok' ? 'ok' : 'err'}">${r.status === 'ok' ? '正常' : '异常'}</span>
        ${r.capped ? ' <span class="tag cap">封顶</span>' : ''}
      </td>
    </tr>`;
  }).join('') || '<tr><td colspan="10" style="color:var(--dim)">暂无数据</td></tr>';

  document.querySelectorAll('#records tr.clickable').forEach(tr => {
    tr.addEventListener('click', () => {
      document.querySelectorAll('#records tr.sel').forEach(x => x.classList.remove('sel'));
      tr.classList.add('sel');
      showTrace(tr.getAttribute('data-tid'));
    });
  });
}

function showTrace(tid) {
  const t = TRACES[tid];
  const host = document.getElementById('trace');
  if (!t) { host.innerHTML = '<span style="color:var(--dim)">未找到该会话的溯源数据。</span>'; return; }
  const kv = [
    ['会话线程', tid, true],
    ['人效事件数', int(t.total_events)],
    ['AI 实际耗时', num(t.total_ai_hours, 3) + ' h'],
    ['等效节省工时', num(t.total_saved_hours, 3) + ' h'],
    ['节省价值', SYM + num(t.total_saved_value, 2)],
    ['平均折算系数', num(t.avg_multiplier, 2) + '×'],
  ];
  const skills = (t.by_skill || []);
  const maxS = Math.max.apply(null, skills.map(s => Number(s.saved_hours) || 0).concat([1]));
  host.innerHTML = `
    <div class="kv">${kv.map(([k, v]) => `<div>${esc(k)}<b style="${typeof v === 'string' && v.length > 16 ? 'font-size:12.5px' : ''}">${esc(v)}</b></div>`).join('')}</div>
    <div style="font-size:12.5px;font-weight:600;margin-bottom:9px">该会话内的技能调用</div>
    ${skills.length ? skills.map(s => `
      <div class="bar" style="margin-bottom:8px">
        <div class="n">${esc(s.skill_name)}</div>
        <div class="t"><i style="width:${Math.max(2, (Number(s.saved_hours) || 0) / maxS * 100).toFixed(1)}%"></i></div>
        <div class="v"><b>${num(s.saved_hours, 3)}</b> h · ${int(s.event_count)} 次</div>
      </div>`).join('')
      : '<div style="color:var(--dim);font-size:12.5px">该会话无技能调用记录（纯对话）。</div>'}`;
}

// ---------- 渲染 ----------
function renderAll() {
  renderKpis();
  renderTimeline();
  hBars('by-intent', DATA.by_intent, 'saved_hours', {unit: 'h', dec: 1});
  hBars('by-skill', DATA.by_skill, 'saved_hours', {unit: 'h', dec: 1});
  hBars('by-user', DATA.by_user, 'saved_hours',
    {label: r => r.username || ('用户 ' + r.user_id), unit: 'h', dec: 1});
  donut('by-source', DATA.by_source);
  renderRecords();

  const cfg = DATA.config || {};
  const mult = cfg.multipliers || {}, labor = cfg.labor_rate || {};
  const toRows = obj => Object.keys(obj || {}).sort((a, b) => obj[b] - obj[a])
    .map(k => ({dimension_value: k, v: obj[k]}));
  hBars('cfg-intent', toRows(mult.by_intent), 'v', {unit: '×', dec: 1});
  hBars('cfg-rate', toRows(labor.rates), 'v', {unit: '元/h', dec: 0});
  hBars('cfg-skill', toRows(mult.by_skill), 'v', {unit: '×', dec: 1});

  const hint = document.getElementById('skill-hint');
  if (DATA.dedupe_tool_under_conversation) {
    hint.innerHTML = '⚠️ 技能调用明细，<b>不可与上方总量相加</b>（去重口径已开启）';
    hint.style.color = '#9a5b00';
  }

  document.getElementById('cfg-summary').innerHTML = [
    ['默认折算系数', num(mult['default'], 1) + '×'],
    ['单事件封顶', num(cfg.max_saved_hours, 1) + ' h'],
    ['最小计入耗时', num((Number(cfg.min_elapsed_ms) || 0) / 1000, 1) + ' s'],
    ['默认工时单价', SYM + num(labor.default_hourly_rate, 0) + '/h'],
  ].map(([k, v]) => `<span class="chip">${esc(k)} <b>${esc(v)}</b></span>`).join('');
}

document.getElementById('gran').addEventListener('click', ev => {
  const b = ev.target.closest('button');
  if (!b) return;
  granCurrent = b.getAttribute('data-g');
  document.querySelectorAll('#gran button').forEach(x => x.classList.toggle('on', x === b));
  renderTimeline();
});

let rz;
window.addEventListener('resize', () => { clearTimeout(rz); rz = setTimeout(renderTimeline, 180); });

renderAll();
</script>
</body>
</html>
"""


# ============================================================
# 3. 渲染与输出
# ============================================================

def render_html(payload: dict[str, Any]) -> str:
    """把数据快照内联进模板（转义 `</` 防止提前闭合 script 标签）。"""
    blob = json.dumps(payload, ensure_ascii=False, default=str, separators=(",", ":"))
    blob = blob.replace("</", "<\\/")
    return _TEMPLATE.replace("__DATA__", blob)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="生成 AI 人效价值分析的独立本地 HTML 预览页（零依赖、离线可用）"
    )
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS,
                        help=f"统计天数，默认 {DEFAULT_DAYS}")
    parser.add_argument("-o", "--output", default=str(DEFAULT_OUTPUT), help="输出 HTML 路径")
    parser.add_argument("--open", action="store_true", help="生成后尝试用系统默认浏览器打开")
    args = parser.parse_args()

    days = max(1, min(int(args.days), 1090))
    print(f"[1/3] 采集近 {days} 天人效数据 ...")
    try:
        payload = build_payload(days)
    except Exception as exc:  # noqa: BLE001
        print(f"    ❌ 数据采集失败: {exc}", file=sys.stderr)
        return 1

    s = payload["summary"]
    print(f"    事件 {int(s.get('total_events') or 0)} 条 · "
          f"节省 {round(float(s.get('total_saved_hours') or 0), 2)} 小时 · "
          f"价值 {payload['currency']} {round(float(s.get('total_saved_value') or 0), 2)}")
    print(f"    趋势点(日/周/月): "
          f"{len(payload['timeline']['day'])}/{len(payload['timeline']['week'])}/{len(payload['timeline']['month'])} · "
          f"会话溯源 {len(payload['traces'])} 个")

    out = Path(args.output).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    print(f"[2/3] 渲染 HTML ...")
    out.write_text(render_html(payload), encoding="utf-8")
    size_kb = out.stat().st_size / 1024
    print(f"    ✅ 已写入 {out} （{size_kb:.1f} KB，含内联数据快照）")

    print(f"[3/3] 打开方式：")
    print(f"    浏览器直接打开: file://{out}")
    if args.open:
        try:
            subprocess.Popen(["xdg-open", str(out)],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            print("    已尝试调用 xdg-open")
        except Exception:  # noqa: BLE001
            print("    未能自动打开，请手动双击文件")
    return 0


if __name__ == "__main__":
    sys.exit(main())
