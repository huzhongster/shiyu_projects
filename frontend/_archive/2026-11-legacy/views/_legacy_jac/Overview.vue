<template>
  <div v-if="o">
    <div class="grid grid-4 mb14">
      <div class="panel kpi-card" :class="k.cls" v-for="k in kpis" :key="k.label">
        <div class="kpi-label">{{ k.label }}</div>
        <div class="kpi-value">{{ fmtNum(k.value) }}</div>
        <div class="kpi-foot">{{ k.foot }}</div>
      </div>
    </div>
    <div class="grid grid-2 mb14">
      <div class="panel"><div class="panel-title">{{ t('每日生产与 NOK 趋势') }}</div><div ref="trendEl" class="chart"></div></div>
      <div class="panel"><div class="panel-title">{{ t('SPC 三级告警分布') }}</div><div ref="pieEl" class="chart"></div></div>
    </div>
    <div class="grid grid-2">
      <div class="panel"><div class="panel-title">{{ t('各产线数据接入量（采集点数）') }}</div><div ref="lineEl" class="chart chart-sm"></div></div>
      <div class="panel">
        <div class="panel-title">{{ t('Cpk 低于 1.33 的拧紧点（需重点关注）') }}</div>
        <table class="tbl">
          <thead><tr><th>{{ t('拧紧点') }}</th><th>Cpk</th><th>{{ t('状态') }}</th></tr></thead>
          <tbody>
            <tr v-for="(v, p) in o.cpkLow" :key="p" class="row-alarm">
              <td>{{ p }}</td><td style="font-family:var(--font-num)">{{ v }}</td>
              <td><span class="tag tag-red">{{ t('能力不足') }}</span></td>
            </tr>
            <tr v-if="!Object.keys(o.cpkLow).length"><td colspan="3" style="color:var(--text-dim)">{{ t('全部点位 Cpk ≥ 1.33') }}</td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- 例行化巡检：把「一次性判异」变成「定时巡检 + 告警闭环」的入口 -->
    <div class="panel" style="margin-top:12px">
      <div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap">
        <div class="panel-title" style="margin:0">{{ t('例行化巡检机制（定时判异 · 预警 · 告警闭环）') }}</div>
        <span class="tag" :class="ins.scheduler?.running ? 'tag-green' : 'tag-red'">
          {{ ins.scheduler?.running ? t('调度器运行中') : t('调度器未运行') }}
        </span>
        <span class="topbar-spacer" style="flex:1"></span>
        <router-link class="btn btn-sm" to="/inspect/plan">{{ t('巡检计划') }}</router-link>
        <router-link class="btn btn-sm" to="/inspect/run">{{ t('执行台账') }}</router-link>
        <router-link class="btn btn-sm" to="/inspect/result">{{ t('告警闭环') }}</router-link>
      </div>
      <div class="grid grid-4" style="margin-top:12px">
        <div>
          <div class="kpi-label">{{ t('巡检计划（启用 / 总数）') }}</div>
          <div class="kpi-value" style="font-size:var(--fs-xl)">{{ fmtNum(ins.ov.taskEnabled) }}<span class="unit">/ {{ fmtNum(ins.ov.taskTotal) }}</span></div>
        </div>
        <div>
          <div class="kpi-label">{{ t('24h 执行次数') }}</div>
          <div class="kpi-value" style="font-size:var(--fs-xl)">{{ fmtNum(ins.ov.runs24h) }}<span class="unit">{{ t('失败 {n}', { n: fmtNum(ins.ov.failed24h) }) }}</span></div>
        </div>
        <div>
          <div class="kpi-label">{{ t('待处理巡检告警') }}</div>
          <div class="kpi-value" style="font-size:var(--fs-xl);color:var(--alarm)">{{ fmtNum(ins.stats.pending) }}<span class="unit">{{ t('累计 {n}', { n: fmtNum(ins.stats.total) }) }}</span></div>
        </div>
        <div>
          <div class="kpi-label">{{ t('下次执行') }}</div>
          <div class="kpi-value" style="font-size:var(--fs-md);line-height:24px">
            <template v-if="ins.ov.nextRun">{{ ins.ov.nextRun.taskId }}<br /><span class="unit">{{ ins.ov.nextRun.at }}</span></template>
            <template v-else>—</template>
          </div>
        </div>
      </div>
    </div>
  </div>
  <div v-else-if="err" class="panel">
    <div class="panel-title">{{ t('总览数据加载失败') }}</div>
    <div style="color:var(--text-dim)">{{ err }}</div>
    <button class="btn btn-sm" style="margin-top:12px" @click="load">{{ t('重新加载') }}</button>
  </div>
  <div v-else class="panel" style="color:var(--text-dim)">{{ t('总览数据加载中…') }}</div>
</template>

<script setup>
import { ref, computed, onMounted, nextTick, watch } from 'vue';
import { getInspectOverview, getInspectScheduler, getInspectStats, getOverview } from '@/api';
import { fmtNum } from '@/utils/format';
import { mountChart, baseAxis, CHART_TEXT, useChartCleanup } from '@/utils/chart';
import { useLocale } from '@/i18n';

const { t, lang } = useLocale();

const o = ref(null);
const err = ref('');
/** 例行化巡检卡片：巡检总览 / 计数 / 调度器状态，接口挂了也不影响主驾驶舱 */
const ins = ref({ ov: {}, stats: {}, scheduler: {} });
const trendEl = ref(null), pieEl = ref(null), lineEl = ref(null);
const chartRefs = { trend: null, pie: null, line: null };

/** 首尾生产日，供 KPI 卡脚注使用（不再写死 2026-10-20 ~ 11-12） */
const span = computed(() => {
  const t = o.value?.dailyTrend || [];
  if (!t.length) return '—';
  return t[0].date + ' ~ ' + t[t.length - 1].date;
});

const kpis = computed(() => {
  const d = o.value;
  const low = d.cpkLow || {};
  const lowN = Object.keys(low).length;
  const worst = d.worstEquipment || {};
  const topDefect = (d.defectTop || [])[0] || {};
  return [
    { label: t('生产车辆（台）'), value: d.vehicles, foot: span.value + ' · ' + t('{n} 个生产日', { n: (d.dailyTrend || []).length }), cls: '' },
    { label: t('拧紧结果记录（条）'), value: d.tightenRecords, foot: t('OK {n} 条', { n: fmtNum(d.okCount) }), cls: '' },
    { label: t('拧紧合格率（%）'), value: d.okRate, foot: t('NOK {n} 条', { n: fmtNum(d.nokCount) }), cls: d.okRate >= 99 ? 'kpi-ok' : 'kpi-warn' },
    { label: t('平均 Cpk（A类点）'), value: d.cpkAvg, foot: t('低于 1.33 点位 {n} 个', { n: lowN }), cls: lowN ? 'kpi-warn' : 'kpi-ok' },
    { label: t('SPC 判异事件（起）'), value: d.spc.total, foot: t('红灯 {a} · 判异 {b}', { a: d.spc.levels['红灯'] || 0, b: d.spc.levels['判异'] || 0 }), cls: 'kpi-danger' },
    { label: t('缺陷事件（起）'), value: d.defectCount, foot: topDefect.code ? t('占比最高：{code} {n} 起', { code: topDefect.code, n: fmtNum(topDefect.count) }) : t('全部缺陷事件'), cls: 'kpi-warn' },
    { label: t('整改工单闭环率（%）'), value: Math.round(d.rwClosed / Math.max(1, d.rwClosed + d.rwOpen) * 100), foot: t('闭环 {a} / 进行中 {b}', { a: d.rwClosed, b: d.rwOpen }), cls: 'kpi-ok' },
    { label: t('设备最低健康度'), value: d.minHealth, foot: worst.code ? t('{code} 健康度最低', { code: worst.code }) : t('预测性维护监测'), cls: 'kpi-danger' },
  ];
});

function renderCharts() {
  const d = o.value;
  chartRefs.trend = mountChart(trendEl.value, {
    backgroundColor: 'transparent', textStyle: CHART_TEXT,
    tooltip: { trigger: 'axis' },
    legend: { data: [t('拧紧记录'), 'NOK'], textStyle: CHART_TEXT, top: 0 },
    grid: { left: 50, right: 20, top: 34, bottom: 26 },
    xAxis: baseAxis({ type: 'category', data: d.dailyTrend.map((x) => x.date.slice(5)) }),
    yAxis: [baseAxis({ type: 'value', name: t('条') }),
            baseAxis({ type: 'value', name: 'NOK', splitLine: { show: false } })],
    series: [
      { name: t('拧紧记录'), type: 'bar', data: d.dailyTrend.map((x) => x.total), barWidth: '55%',
        itemStyle: { color: { type: 'linear', x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: '#478FDC' }, { offset: 1, color: 'rgba(71,143,220,0.25)' }] }, borderRadius: [4, 4, 0, 0] } },
      { name: 'NOK', type: 'line', yAxisIndex: 1, data: d.dailyTrend.map((x) => x.nok), smooth: true,
        lineStyle: { color: '#CC000C', width: 2 }, itemStyle: { color: '#CC000C' }, symbolSize: 6 },
    ],
  });
  const lv = d.spc.levels;
  chartRefs.pie = mountChart(pieEl.value, {
    backgroundColor: 'transparent', textStyle: CHART_TEXT,
    tooltip: { trigger: 'item' },
    legend: { bottom: 0, textStyle: CHART_TEXT },
    series: [{
      type: 'pie', radius: ['48%', '72%'], center: ['50%', '44%'],
      label: { color: '#111111', fontSize: 12 },
      data: [
        { name: t('红灯（在线拦截）'), value: lv['红灯'] || 0, itemStyle: { color: '#CC000C' } },
        { name: t('判异（触发整改）'), value: lv['判异'] || 0, itemStyle: { color: '#EB6100' } },
        { name: t('预警（持续关注）'), value: lv['预警'] || 0, itemStyle: { color: '#478FDC' } },
      ],
    }],
  });
  chartRefs.line = mountChart(lineEl.value, {
    backgroundColor: 'transparent', textStyle: CHART_TEXT,
    tooltip: { trigger: 'axis' },
    grid: { left: 90, right: 30, top: 20, bottom: 26 },
    xAxis: baseAxis({ type: 'value' }),
    yAxis: baseAxis({ type: 'category', data: d.lines.map((l) => l.name) }),
    series: [{
      type: 'bar', data: d.lines.map((l) => l.value), barWidth: 16,
      label: { show: true, position: 'right', color: '#666666', formatter: (p) => fmtNum(p.value) },
      itemStyle: { color: '#478FDC', borderRadius: [0, 4, 4, 0] },
    }],
  });
}

useChartCleanup(
  { get value() { return chartRefs.trend; } },
  { get value() { return chartRefs.pie; } },
  { get value() { return chartRefs.line; } }
);

onMounted(load);

async function load() {
  err.value = '';
  loadInspect();
  try {
    o.value = await getOverview();
  } catch (e) {
    o.value = null;
    err.value = t('接口 /api/v1/overview/kpi 调用失败：') + (e.message || e);
    return;
  }
  await nextTick();
  renderCharts();
}

// 切语言后重绘：ECharts option 里的图例/轴名是渲染时算好的，不会自己跟着变
watch(lang, () => {
  if (!o.value) return;
  nextTick(renderCharts);
});

async function loadInspect() {
  const [ov, stats, scheduler] = await Promise.all([
    getInspectOverview().catch(() => ({})),
    getInspectStats().catch(() => ({})),
    getInspectScheduler().catch(() => ({})),
  ]);
  ins.value = { ov: ov || {}, stats: stats || {}, scheduler: scheduler || {} };
}
</script>
