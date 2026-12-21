/**
 * 时序示波器 option（纯函数）+ 迷你 sparkline 路径。
 *
 * 深色监视区只在页面内嵌一块，外层仍是白卡片；图表不用 dataZoom，
 * 交互交给页面自己的时间轴，避免两套缩放逻辑打架。
 */
import { fmtClock } from '@/utils/tsEvents';
import { fmtNum } from '@/utils/format';

export const PARAM_META = [
  { param: 'bearing_temp_c', metric: 'BRG', label: '轴承温度', unit: '℃', color: '#CC000C' },
  { param: 'vib_mm_s', metric: 'VIB', label: '振动速度', unit: 'mm/s', color: '#EB6100' },
  { param: 'temp_c', metric: 'TMP', label: '绕组温度', unit: '℃', color: '#52779E' },
  { param: 'current_a', metric: 'CUR', label: '主电流', unit: 'A', color: '#52779E' },
  { param: 'speed_rpm', metric: 'SPD', label: '转速', unit: 'rpm', color: '#1BA86E' },
  { param: 'unbalance_um', metric: 'UNB', label: '不平衡量', unit: 'μm', color: '#666666' },
  { param: 'bearing_index', metric: 'BRG_INDEX', label: '轴承指数', unit: '', color: '#999999' },
];

const SEGMENT_STYLE = {
  limit_high: { area: 'rgba(204,0,12,0.10)', line: '#CC000C', label: '越上限' },
  limit_low: { area: 'rgba(204,0,12,0.10)', line: '#CC000C', label: '越下限' },
  jitter: { area: 'rgba(235,97,0,0.16)', line: '#EB6100', label: '抖动' },
  abnormal_jitter: { area: 'rgba(204,0,12,0.14)', line: '#CC000C', label: '异常抖动' },
  drift: { area: 'rgba(82,119,158,0.12)', line: '#52779E', label: '趋势漂移' },
  stuck: { area: 'rgba(153,153,153,0.14)', line: '#999999', label: '卡滞' },
  missing: { area: 'rgba(153,153,153,0.10)', line: '#666666', label: '缺测' },
  shift: { area: 'rgba(204,0,12,0.12)', line: '#CC000C', label: '台阶突变' },
};

const AXIS = {
  axisLine: { lineStyle: { color: 'rgba(17,17,17,0.35)' } },
  axisTick: { show: false },
  axisLabel: { color: '#666666', fontSize: 12 },
  splitLine: { lineStyle: { color: 'rgba(17,17,17,0.12)' } },
};

export function buildScopeOption({
  rows, chart, unit, cursorMs, selectedSegment = null, scanPoints = [], hidden = {}, t = (s) => s,
}) {
  const hide = hidden || {};
  const data = (rows || []).map((r) => [r.tsMs, r.value]);
  const firstMs = data.length ? data[0][0] : 0;
  const lastMs = data.length ? data[data.length - 1][0] : 0;
  const spanMs = Math.max(0, lastMs - firstMs);
  const segments = (chart && chart.segments ? chart.segments : []).slice(0, 40);
  const points = (chart && chart.points ? chart.points : []).slice(0, 200);
  const detectors = (chart && chart.detectors) || {};
  const lim = detectors.limit || {};
  const baseline = (chart && chart.baseline) || {};

  const marks = [];
  if (lim.mode === 'absolute' && lim.high != null) {
    marks.push({
      yAxis: lim.high,
      lineStyle: { color: '#EB6100', type: 'dashed', width: 1 },
      label: { formatter: `${t('检测上限')} ${lim.high}`, color: '#EB6100', position: 'insideEndTop', fontSize: 10 },
    });
  }
  if (lim.mode === 'absolute' && lim.low != null) {
    marks.push({
      yAxis: lim.low,
      lineStyle: { color: '#EB6100', type: 'dashed', width: 1 },
      label: { formatter: `${t('检测下限')} ${lim.low}`, color: '#EB6100', position: 'insideEndBottom', fontSize: 10 },
    });
  }
  if (baseline.mean != null && Number.isFinite(Number(baseline.mean))) {
    marks.push({
      yAxis: Number(baseline.mean),
      lineStyle: { color: 'rgba(153,153,153,0.55)', type: 'dotted', width: 1 },
      label: { formatter: t('基线均值'), color: '#999999', position: 'insideEndBottom', fontSize: 10 },
    });
  }
  if (cursorMs) {
    marks.push({
      xAxis: cursorMs,
      lineStyle: { color: 'rgba(82,119,158,0.65)', type: 'dashed', width: 1 },
      label: { show: false },
    });
  }

  const showLabel = segments.length <= 6;
  const areas = [];
  let selectedArea = null;
  if (selectedSegment && Number.isFinite(Number(selectedSegment.startMs))
    && Number.isFinite(Number(selectedSegment.endMs))) {
    const a = Number(selectedSegment.startMs);
    const b = Number(selectedSegment.endMs);
    if (b > a) {
      selectedArea = [{
        xAxis: a,
        itemStyle: { color: 'rgba(17,17,17,0.055)', borderColor: '#111111', borderWidth: 1.5, borderType: 'dashed' },
      }, { xAxis: b }];
    }
  }
  if (!hide.segments) {
    for (const seg of segments) {
      const meta = SEGMENT_STYLE[seg.type] || { area: 'rgba(153,153,153,0.12)', line: '#999999', label: seg.type };
      const first = {
        xAxis: seg.startMs,
        itemStyle: { color: meta.area, borderColor: meta.line, borderWidth: 1 },
      };
      if (showLabel && seg.endMs - seg.startMs > 60_000) {
        first.label = {
          show: true,
          position: 'insideTop',
          formatter: `${t(meta.label)}\n${seg.peak == null ? '' : seg.peak}${unit || ''}`,
          color: '#FFFFFF',
          backgroundColor: meta.line,
          padding: [2, 4],
          borderRadius: 2,
          fontSize: 10,
        };
      }
      areas.push([first, { xAxis: seg.endMs }]);
    }
  }
  // 选中段最后画，保证正常检测段的填充不会盖掉深色选中边框
  if (selectedArea) areas.push(selectedArea);

  const inLimitSegment = (p) => segments.some((s) => String(s.type || '').startsWith('limit')
    && p.tsMs >= s.startMs && p.tsMs <= s.endMs);
  // 持续越限段已用整段色块表达，不再把段内每个点都铺成红点，避免曲线被点淹没；
  // 孤立越限点仍单独标出。
  const limitPts = points
    .filter((p) => String(p.type || '').startsWith('limit') && !inLimitSegment(p))
    .map((p) => [p.tsMs, p.value]);
  const outlierPts = points
    .filter((p) => p.type === 'outlier')
    .map((p) => [p.tsMs, p.value]);
  // 扫描命中点补画在曲线上：/ts/chart 用长基线，短窗野值可能不出图，
  // 事件流（扫描）才是当前窗口的判定依据，二者叠加避免“图正常、事件红灯”。
  const scanPts = (scanPoints || [])
    .filter((p) => Number.isFinite(Number(p.tsMs)) && Number.isFinite(Number(p.value)))
    .map((p) => [Number(p.tsMs), Number(p.value)]);
  const seen = new Set(outlierPts.map((p) => p[0]));
  for (const p of scanPts) if (!seen.has(p[0])) { outlierPts.push(p); seen.add(p[0]); }

  const series = [{
    name: `${t('实测')}`,
    type: 'line',
    data: hide.measured ? [] : data,
    showSymbol: false,
    smooth: 0.12,
    sampling: 'lttb',
    lineStyle: {
      color: '#52779E',
      width: 1.5,
      shadowBlur: 8,
      shadowColor: 'rgba(82,119,158,0.55)',
    },
    itemStyle: { color: '#52779E' },
    areaStyle: hide.measured ? undefined : {
      color: {
        type: 'linear', x: 0, y: 0, x2: 0, y2: 1,
        colorStops: [
          { offset: 0, color: 'rgba(82,119,158,0.22)' },
          { offset: 1, color: 'rgba(82,119,158,0.01)' },
        ],
      },
    },
    markLine: marks.length ? { symbol: 'none', silent: true, data: marks } : undefined,
    markArea: areas.length ? { silent: true, data: areas } : undefined,
    z: 3,
  }];

  if (!hide.limit && limitPts.length) {
    series.push({
      name: t('越限点'),
      type: 'scatter',
      data: limitPts,
      symbolSize: 7,
      itemStyle: { color: '#CC000C', borderColor: '#111111', borderWidth: 1, shadowBlur: 8, shadowColor: '#CC000C' },
      z: 6,
    });
  }
  if (!hide.outlier && outlierPts.length) {
    series.push({
      name: t('野值点'),
      type: 'scatter',
      data: outlierPts,
      symbolSize: 6,
      itemStyle: { color: '#EB6100', borderColor: '#111111', borderWidth: 1 },
      z: 6,
    });
  }

  return {
    backgroundColor: 'transparent',
    animation: false,
    animationDurationUpdate: 260,
    animationEasingUpdate: 'cubicOut',
    textStyle: {
      color: '#666666',
      fontFamily: '"Alibaba PuHuiTi 3.0", "Alibaba PuHuiTi", "PingFang SC", "Microsoft YaHei", "Noto Sans SC", sans-serif',
    },
    grid: { left: 48, right: 14, top: 18, bottom: 26 },
    tooltip: {
      trigger: 'axis',
      renderMode: 'richText',
      axisPointer: { type: 'line', lineStyle: { color: 'rgba(82,119,158,0.45)' } },
      backgroundColor: 'rgba(255,255,255,0.94)',
      borderColor: 'rgba(82,119,158,0.20)',
      textStyle: { color: '#111111', fontSize: 12 },
      formatter: (params) => {
        const list = Array.isArray(params) ? params : [params];
        if (!list.length) return '';
        const main = list.find((p) => p && p.seriesType === 'line') || list.find(Boolean);
        if (!main) return '';
        const pair = Array.isArray(main.value) ? main.value : [main.axisValue, main.value];
        const ts = Number(pair[0]);
        const lines = [fmtClock(ts)];
        if (main.seriesType === 'line') {
          const row = (rows || [])[main.dataIndex] || {};
          const type = row.type && SEGMENT_STYLE[row.type] ? t(SEGMENT_STYLE[row.type].label) : '';
          lines.push(`${t('实测')}: ${fmtNum(pair[1])} ${unit || ''}${type ? ` · ${type}` : ''}`);
        }
        for (const p of list) {
          if (!p || p.seriesType !== 'scatter') continue;
          const v = Array.isArray(p.value) ? p.value : [p.axisValue, p.value];
          lines.push(`${p.seriesName || t('异常点')}: ${fmtNum(v[1])} ${unit || ''}`);
        }
        if (lim.mode === 'absolute') {
          if (lim.high != null) lines.push(`${t('检测上限')}: ${fmtNum(lim.high)} ${unit || ''}`);
          if (lim.low != null) lines.push(`${t('检测下限')}: ${fmtNum(lim.low)} ${unit || ''}`);
        }
        if (baseline.mean != null && Number.isFinite(Number(baseline.mean))) {
          lines.push(`${t('基线均值')}: ${fmtNum(baseline.mean)} ${unit || ''}`);
        }
        return lines.join('\n');
      },
    },
    xAxis: {
      type: 'time',
      ...AXIS,
      axisLabel: {
        ...AXIS.axisLabel,
        formatter: (value) => (spanMs <= 6 * 3600_000
          ? fmtClock(value).slice(11, 16)
          : fmtClock(value).slice(5, 16)),
      },
    },
    yAxis: {
      type: 'value',
      scale: true,
      name: unit || '',
      nameTextStyle: { color: '#666666', fontSize: 10, padding: [0, 0, 0, -30] },
      ...AXIS,
      axisLabel: { ...AXIS.axisLabel, showMinLabel: false, showMaxLabel: false },
      min: (v) => {
        const span = Math.max(v.max - v.min, 0.001);
        const near = (x) => x >= v.min - span * 0.6 && x <= v.max + span * 0.6;
        let lo = v.min;
        if (lim.mode === 'absolute' && Number.isFinite(Number(lim.high)) && near(Number(lim.high))) {
          lo = Math.min(lo, Number(lim.high));
        }
        if (lim.mode === 'absolute' && Number.isFinite(Number(lim.low)) && near(Number(lim.low))) {
          lo = Math.min(lo, Number(lim.low));
        }
        return lo - span * 0.08;
      },
      max: (v) => {
        const span = Math.max(v.max - v.min, 0.001);
        const near = (x) => x >= v.min - span * 0.6 && x <= v.max + span * 0.6;
        let hi = v.max;
        if (lim.mode === 'absolute' && Number.isFinite(Number(lim.high)) && near(Number(lim.high))) {
          hi = Math.max(hi, Number(lim.high));
        }
        return hi + span * 0.08;
      },
    },
    series,
  };
}

export function sparkPath(values, width = 120, height = 32, padding = 2) {
  const rows = (values || []).map(Number).filter((v) => Number.isFinite(v));
  if (rows.length < 2) return '';
  const min = Math.min(...rows);
  const max = Math.max(...rows);
  const span = max - min || 1;
  const step = (width - padding * 2) / (rows.length - 1);
  return rows.map((v, i) => {
    const x = padding + i * step;
    const y = height - padding - ((v - min) / span) * (height - padding * 2);
    return `${i ? 'L' : 'M'}${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(' ');
}

export function sparkAreaPath(values, width = 120, height = 32, padding = 2) {
  const line = sparkPath(values, width, height, padding);
  if (!line) return '';
  return `${line} L${width - padding},${height - padding} L${padding},${height - padding} Z`;
}
