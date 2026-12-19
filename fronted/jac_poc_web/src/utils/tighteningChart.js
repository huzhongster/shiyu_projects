/**
 * 拧紧质量分析图表构造（纯函数，无 DOM / 无请求）。
 *
 * ## 为什么单独一个文件
 *
 * 拧紧的曲线和 `/spc` 的涂装参数曲线看似一样，其实契约完全不同：
 *
 * - `/spc` 的点位曲线把**规格限**放在 `limits.ucl/cl/lcl`（历史字段错位，见
 *   `utils/spcChart.js` 的注释），控制限另存 `sclUcl/sclCl/sclLcl`；
 * - `/tightening/*` 用的是正常语义：`limits.{lsl,usl,target}` 是**规格限**，
 *   控制图的 `charts[key].{cl,ucl,lcl}` 才是**控制限**。
 *
 * 两套混着写必然出现「规格线画成控制线」的错觉，所以这里不复用 `spcChart.js`，
 * 只复用主题色。
 *
 * ## 一条硬规则：markLine 里不能有空值
 *
 * ECharts 收到 `{ yAxis: null }` 会整条 markLine 报 "Invalid markLine data" 并
 * 放弃绘制，表现出来是「图上有曲线但没有参考线」。后端在样本不足 / 规格限缺失
 * 时**确实**会返回 `lsl: null`，所以所有参考线必须先经过 `finite()` 过滤。
 */
import { CHART_COLORS, CHART_FONT } from './chartTheme';

/** 拧紧曲线用色：实测点沿用主色，超差/控制限沿用警示色 */
export const TIGHT_LINE = {
  value: CHART_COLORS.primary,
  ok: CHART_COLORS.success,
  nok: CHART_COLORS.danger,
  cl: CHART_COLORS.success,
  ctrl: CHART_COLORS.danger,
  spec: CHART_COLORS.warning,
  cap: '#7A4EAB',
};

/** 只放行有限数字 —— markLine / markArea 收到 null 会静默失效 */
function finite(v) {
  const n = typeof v === 'string' ? Number(v) : v;
  return typeof n === 'number' && Number.isFinite(n) ? n : null;
}

/** 后端时间形如 `2026-01-28 10:16:04`；`new Date()` 在部分浏览器上不认空格分隔 */
export function toTime(ts) {
  if (!ts) return null;
  const t = new Date(String(ts).replace(' ', 'T')).getTime();
  return Number.isFinite(t) ? t : null;
}

/** 轴标签用的短时间：`MM-DD HH:mm` */
export function shortTs(ts) {
  const s = String(ts || '');
  return s.length >= 16 ? s.slice(5, 16) : s;
}

/** 数值展示：null / NaN 一律 `—`，绝不显示 "null" */
export function fmtValue(v, decimals = 2) {
  const n = finite(v);
  return n === null ? '—' : n.toFixed(decimals);
}

/**
 * 参考线集合：控制限（虚线）+ 规格限（实线）+ 物理上限。
 * @param {{limits?: object, hardCap?: object, decimals?: number}} p
 * @returns {object[]} 可直接塞进 `series.markLine.data`
 */
export function markLineData({ limits, hardCap, decimals = 2 } = {}) {
  const L = limits || {};
  const out = [];
  const add = (y, name, color, type) => {
    const v = finite(y);
    if (v === null) return;
    out.push({
      yAxis: v,
      name,
      lineStyle: { color, type, width: type === 'solid' ? 1.4 : 1.2, opacity: 0.9 },
      label: { formatter: `${name} ${v.toFixed(decimals)}`, color, fontSize: 11, position: 'insideEndTop' },
    });
  };
  add(L.usl, 'USL', TIGHT_LINE.spec, 'solid');
  add(L.target, 'TGT', CHART_COLORS.text, 'dotted');
  add(L.lsl, 'LSL', TIGHT_LINE.spec, 'solid');
  if (hardCap) add(hardCap.value, 'MAX', TIGHT_LINE.cap, 'dashed');
  return out;
}

/** 控制限参考线：CL / UCL / LCL（+ 规格限对照） */
export function controlLineData({ cl, ucl, lcl, spec, hardCap, decimals = 2 } = {}) {
  const out = [];
  const add = (y, name, color, type) => {
    const v = finite(y);
    if (v === null) return;
    out.push({
      yAxis: v,
      name,
      lineStyle: { color, type, width: 1.2, opacity: 0.9 },
      label: { formatter: `${name} ${v.toFixed(decimals)}`, color, fontSize: 11, position: 'insideEndTop' },
    });
  };
  add(ucl, 'UCL', TIGHT_LINE.ctrl, 'dashed');
  add(cl, 'CL', TIGHT_LINE.cl, 'dashed');
  add(lcl, 'LCL', TIGHT_LINE.ctrl, 'dashed');
  // 规格限比控制限更"外圈"时才是正常状态；两者同时画出来才能看出
  // 「过程受控但能力不足」这种最常见的情况。
  if (spec) {
    add(spec.usl, 'USL', TIGHT_LINE.spec, 'solid');
    add(spec.lsl, 'LSL', TIGHT_LINE.spec, 'solid');
  }
  if (hardCap) add(hardCap.value, 'MAX', TIGHT_LINE.cap, 'dotted');
  return out;
}

/** 公共坐标轴样式（浅色主题，与 dashboard.css 的线色一致） */
function axisX(kind, extra) {
  return Object.assign(
    {
      type: kind,
      axisLine: { lineStyle: { color: CHART_COLORS.controlLine } },
      axisTick: { lineStyle: { color: CHART_COLORS.controlLine } },
      axisLabel: { color: CHART_COLORS.text, fontSize: 11 },
      splitLine: { show: false },
    },
    extra || {}
  );
}

function axisY(extra) {
  return Object.assign(
    {
      type: 'value',
      scale: true,
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: CHART_COLORS.text, fontSize: 11 },
      splitLine: { lineStyle: { color: CHART_COLORS.line } },
    },
    extra || {}
  );
}

const noData = (text) => ({
  type: 'text',
  left: 'center',
  top: 'middle',
  silent: true,
  style: { text, fill: CHART_COLORS.muted, fontSize: 13 },
});

/** 单指标走势（实时曲线页选单一指标时用） */
export function trendOption({
  points = [], limits, hardCap, unit = '', decimals = 2, name = '', emptyText = '',
} = {}) {
  const rows = (points || [])
    .map((p) => ({ t: toTime(p.ts), raw: p, v: finite(p.value) }))
    .filter((r) => r.t !== null);
  const arr = rows.filter((r) => r.v !== null);
  const lines = markLineData({ limits, hardCap, decimals });
  const dense = arr.length > 200;

  return {
    backgroundColor: 'transparent',
    textStyle: { color: CHART_COLORS.text, fontFamily: CHART_FONT },
    animationDuration: 300,
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'line', lineStyle: { color: CHART_COLORS.controlLine } },
      valueFormatter: (v) => (finite(v) === null ? '—' : `${Number(v).toFixed(decimals)} ${unit}`),
    },
    grid: { left: 64, right: 28, top: 24, bottom: 56 },
    dataZoom: [
      { type: 'inside', filterMode: 'none' },
      {
        type: 'slider', height: 18, bottom: 10, borderColor: 'rgba(82,119,158,0.35)',
        textStyle: { color: CHART_COLORS.text, fontSize: 10 }, filterMode: 'none',
      },
    ],
    xAxis: axisX('time'),
    yAxis: axisY({ name: unit, nameTextStyle: { color: CHART_COLORS.muted, fontSize: 11 } }),
    graphic: arr.length ? [] : [noData(emptyText)],
    series: [{
      name: name || unit,
      type: 'line',
      showSymbol: !dense,
      symbolSize: 5,
      sampling: dense ? 'lttb' : undefined,
      // 实测值的节点按状态上色：NOK 红、OK 绿，未知保持主色。
      // 用 data 项的 itemStyle 而不是 visualMap，因为状态是离散三态。
      data: rows.map((r) => ({
        value: r.t === null ? null : [r.t, r.v],
        itemStyle: r.raw.status === 'nok' ? { color: TIGHT_LINE.nok }
          : r.raw.status === 'ok' ? { color: TIGHT_LINE.ok } : undefined,
      })),
      connectNulls: false,
      lineStyle: { color: TIGHT_LINE.value, width: 1.4 },
      markLine: lines.length ? { symbol: 'none', silent: true, data: lines } : undefined,
    }],
  };
}

/**
 * 三指标联动走势（扭矩 / 角度 / 旋入角）。
 *
 * 三个指标的量级差两个数量级（扭矩 ~50Nm、旋入角 ~2700°），共用一根 Y 轴会把
 * 扭矩压成一条直线，所以用三个独立 grid + `axisPointer.link` 联动游标；
 * dataZoom 同时作用于三根 time 轴，保证缩放范围一致。
 */
export function multiTrendOption({ blocks = [], emptyText = '' } = {}) {
  const visible = blocks.filter((b) => b && b.points && b.points.length);
  const grids = [];
  const xAxes = [];
  const yAxes = [];
  const series = [];
  const n = Math.max(visible.length, 1);
  const top0 = 8;
  const gap = 18;
  const usable = 76; // 百分比：留给底部 slider 与图例
  const h = (usable - gap * (n - 1)) / n;

  visible.forEach((b, i) => {
    const top = top0 + i * (h + gap);
    const idx = i;
    grids.push({ left: 70, right: 26, top: `${top}%`, height: `${h}%` });
    xAxes.push(axisX('time', {
      gridIndex: idx,
      axisLabel: { show: i === visible.length - 1, color: CHART_COLORS.text, fontSize: 11 },
    }));
    yAxes.push(axisY({
      gridIndex: idx,
      name: b.unit || '',
      nameTextStyle: { color: CHART_COLORS.muted, fontSize: 11 },
    }));
    const rows = (b.points || [])
      .map((p) => ({ t: toTime(p.ts), raw: p, v: finite(p.value) }))
      .filter((r) => r.t !== null);
    const lines = markLineData({ limits: b.limits, hardCap: b.hardCap, decimals: b.decimals });
    series.push({
      name: b.label || b.key,
      type: 'line',
      xAxisIndex: idx,
      yAxisIndex: idx,
      showSymbol: rows.length <= 200,
      symbolSize: 4,
      data: rows.map((r) => ({
        value: r.t === null ? null : [r.t, r.v],
        itemStyle: r.raw.status === 'nok' ? { color: TIGHT_LINE.nok }
          : r.raw.status === 'ok' ? { color: TIGHT_LINE.ok } : undefined,
      })),
      lineStyle: { color: TIGHT_LINE.value, width: 1.3 },
      markLine: lines.length ? { symbol: 'none', silent: true, data: lines } : undefined,
    });
  });

  return {
    backgroundColor: 'transparent',
    textStyle: { color: CHART_COLORS.text, fontFamily: CHART_FONT },
    animationDuration: 300,
    tooltip: { trigger: 'axis', axisPointer: { type: 'line', lineStyle: { color: CHART_COLORS.controlLine } } },
    axisPointer: { link: [{ xAxisIndex: 'all' }] },
    legend: { top: 0, right: 8, itemHeight: 8, itemWidth: 14, textStyle: { color: CHART_COLORS.text, fontSize: 11 } },
    grid: grids,
    xAxis: xAxes,
    yAxis: yAxes,
    dataZoom: [
      { type: 'inside', xAxisIndex: visible.map((_, i) => i), filterMode: 'none' },
      {
        type: 'slider', xAxisIndex: visible.map((_, i) => i), height: 18, bottom: 6,
        borderColor: 'rgba(82,119,158,0.35)', textStyle: { color: CHART_COLORS.text, fontSize: 10 },
        filterMode: 'none',
      },
    ],
    graphic: visible.length ? [] : [noData(emptyText)],
    series,
  };
}

/** I-MR 单值图：控制限虚线 + 规格限实线 + 判异点用红色方块标出 */
export function controlChartOption({
  chart, spec, hardCap, unit = '', decimals = 2, name = '', emptyText = '',
} = {}) {
  const c = chart || {};
  const pts = c.points || [];
  const hits = new Set((c.hits || []).map((h) => h.index));
  // 优先时间轴：`/spc` 的每个控制图点都带 ts（后端 control_chart 负责回填）。
  // 万一日后契约又退化成「只有数值没有时间」，这里退化成序号轴把曲线画出来，
  // 而不是像以前那样整行过滤成空图 —— 空图比丢时间标签更难排查。
  const timed = pts
    .map((p, i) => ({ t: toTime(c.ts && c.ts[i] ? c.ts[i] : p.ts), i, v: finite(p.value) }))
    .filter((r) => r.t !== null && r.v !== null);
  const fallback = timed.length
    ? []
    : pts.map((p, i) => ({ t: i + 1, i, v: finite(p.value) })).filter((r) => r.v !== null);
  const rows = timed.length ? timed : fallback;
  const lines = controlLineData({ cl: c.cl, ucl: c.ucl, lcl: c.lcl, spec, hardCap, decimals });

  return {
    backgroundColor: 'transparent',
    textStyle: { color: CHART_COLORS.text, fontFamily: CHART_FONT },
    animationDuration: 300,
    tooltip: {
      trigger: 'axis',
      valueFormatter: (v) => (finite(v) === null ? '—' : `${Number(v).toFixed(decimals)} ${unit}`),
    },
    grid: { left: 66, right: 28, top: 24, bottom: 56 },
    dataZoom: [
      { type: 'inside', filterMode: 'none' },
      {
        type: 'slider', height: 18, bottom: 10, borderColor: 'rgba(82,119,158,0.35)',
        textStyle: { color: CHART_COLORS.text, fontSize: 10 }, filterMode: 'none',
      },
    ],
    xAxis: timed.length
      ? axisX('time')
      : axisX('value', {
        minInterval: 1,
        axisLabel: {
          color: CHART_COLORS.text,
          fontSize: 11,
          formatter: (v) => `#${Math.round(Number(v))}`,
        },
      }),
    yAxis: axisY({ name: unit, nameTextStyle: { color: CHART_COLORS.muted, fontSize: 11 } }),
    graphic: rows.length ? [] : [noData(emptyText)],
    series: [{
      name: name || unit,
      type: 'line',
      showSymbol: rows.length <= 200,
      symbolSize: 5,
      data: rows.map((r) => ({
        value: [r.t, r.v],
        itemStyle: hits.has(r.i)
          ? { color: TIGHT_LINE.nok, borderColor: TIGHT_LINE.nok, borderWidth: 2 }
          : { color: TIGHT_LINE.value },
      })),
      lineStyle: { color: TIGHT_LINE.value, width: 1.4 },
      markLine: lines.length ? { symbol: 'none', silent: true, data: lines } : undefined,
    }],
  };
}
