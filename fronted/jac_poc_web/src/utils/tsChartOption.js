/**
 * TDengine 时序图 → ECharts option 的纯函数。
 *
 * 同时服务数据底座曲线和 AI 问答图表卡；不读 DOM、不发请求，方便复用与单测。
 * 只消费后端 `/ts/chart` 的 DTO，不信任任意 ECharts spec，避免把模型输出直接
 * 当 option 执行（HTML tooltip / graphic 注入面）。
 */
import { baseAxis, CHART_TEXT } from '@/utils/chart';

const AREA_STYLE = {
  limit_high: { color: 'rgba(204,0,12,0.22)', border: '#CC000C' },
  limit_low: { color: 'rgba(204,0,12,0.22)', border: '#CC000C' },
  jitter: { color: 'rgba(235,97,0,0.20)', border: '#EB6100' },
  abnormal_jitter: { color: 'rgba(204,0,12,0.26)', border: '#CC000C' },
  drift: { color: 'rgba(82,119,158,0.18)', border: '#52779E' },
  stuck: { color: 'rgba(153,153,153,0.20)', border: '#666666' },
  missing: { color: 'rgba(153,153,153,0.14)', border: '#999999' },
  shift: { color: 'rgba(204,0,12,0.16)', border: '#CC000C' },
};

function typeLabel(type, t) {
  return {
    limit_high: t('越上限'), limit_low: t('越下限'), outlier: t('野值'),
    jitter: t('抖动段'), abnormal_jitter: t('异常抖动段'), drift: t('漂移段'),
    stuck: t('卡滞段'), missing: t('缺测段'), shift: t('台阶突变'),
  }[type] || type;
}

const fmtTs = (ms) => (ms == null ? '' : new Date(ms).toLocaleString());

/**
 * @param {object} spec `/api/v1/ts/chart` 返回的图表 DTO
 * @param {(s:string, p?:object)=>string} t i18n 函数
 */
export function buildTsChartOption(spec, t = (s) => s) {
  const rows = spec.series || [];
  const data = rows.map((r) => [r.tsMs, r.value]);
  const points = spec.points || [];
  const segments = spec.segments || [];
  const marks = [];
  const lim = (spec.detectors && spec.detectors.limit) || {};
  if (lim.mode === 'absolute') {
    if (lim.high != null) {
      marks.push({
        yAxis: lim.high,
        lineStyle: { color: '#EB6100', type: 'dashed', width: 1 },
        label: { formatter: `${t('检测上限')} ${lim.high}`, color: '#EB6100', position: 'insideEndTop' },
      });
    }
    if (lim.low != null) {
      marks.push({
        yAxis: lim.low,
        lineStyle: { color: '#EB6100', type: 'dashed', width: 1 },
        label: { formatter: `${t('检测下限')} ${lim.low}`, color: '#EB6100', position: 'insideEndBottom' },
      });
    }
  }

  const showAreaLabel = segments.length <= 8;
  const areas = [];
  for (const seg of segments) {
    if (seg.startMs == null || seg.endMs == null) continue;
    const meta = AREA_STYLE[seg.type] || { color: 'rgba(153,153,153,0.12)', border: '#999999' };
    const first = {
      xAxis: seg.startMs,
      itemStyle: { color: meta.color, borderColor: meta.border, borderWidth: 1 },
    };
    if (showAreaLabel) {
      first.label = {
        show: true,
        position: ['limit_low', 'missing', 'stuck'].includes(seg.type) ? 'insideBottom' : 'insideTop',
        formatter: `${typeLabel(seg.type, t)}\n${seg.peak == null ? '' : seg.peak}${spec.unit || ''}`,
        color: '#FFFFFF',
        backgroundColor: meta.border,
        padding: [2, 5],
        borderRadius: 2,
        fontSize: 10,
      };
    }
    areas.push([first, { xAxis: seg.endMs }]);
  }

  const limitPts = points.filter((p) => String(p.type || '').startsWith('limit')).map((p) => [p.tsMs, p.value]);
  const outlierPts = points.filter((p) => p.type === 'outlier').map((p) => [p.tsMs, p.value]);

  const series = [{
    name: `${spec.label || spec.param || ''}${spec.unit ? `（${spec.unit}）` : ''}`,
    type: 'line',
    showSymbol: rows.length <= 200,
    symbolSize: 4,
    data,
    lineStyle: { color: '#52779E', width: 1.4 },
    itemStyle: { color: '#52779E' },
    markLine: marks.length ? { symbol: 'none', silent: true, data: marks } : undefined,
    markArea: areas.length ? { silent: true, data: areas } : undefined,
  }];
  if (limitPts.length) {
    series.push({
      name: t('越限点'), type: 'scatter', data: limitPts, symbolSize: 9,
      itemStyle: { color: '#CC000C', borderColor: '#FFFFFF', borderWidth: 1 }, z: 5,
    });
  }
  if (outlierPts.length) {
    series.push({
      name: t('野值点'), type: 'scatter', data: outlierPts, symbolSize: 8,
      itemStyle: { color: '#EB6100' }, z: 5,
    });
  }

  return {
    backgroundColor: 'transparent',
    textStyle: CHART_TEXT,
    animation: false,
    tooltip: {
      // 关键：服务端数据 + 模型链路都不能把 HTML 当 tooltip 执行
      trigger: 'axis',
      renderMode: 'richText',
      formatter: (ps) => {
        const p = ps && ps[0];
        if (!p) return '';
        if (p.seriesType === 'scatter') {
          const v = p.value || [];
          return `${fmtTs(v[0])}\n${p.seriesName} ${v[1]} ${spec.unit || ''}`;
        }
        const raw = rows[p.dataIndex] || {};
        return `${fmtTs(raw.tsMs)}\n${raw.value} ${spec.unit || ''}`;
      },
    },
    legend: { textStyle: CHART_TEXT, top: 0 },
    grid: { left: 58, right: 28, top: 38, bottom: 62 },
    dataZoom: [
      { type: 'inside' },
      { type: 'slider', height: 18, bottom: 14, borderColor: 'rgba(82,119,158,0.35)', textStyle: { color: '#666666' } },
    ],
    xAxis: baseAxis({ type: 'time' }),
    yAxis: baseAxis({ type: 'value', scale: true, name: spec.unit || '' }),
    series,
  };
}
