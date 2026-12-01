<template>
  <div v-if="E">
    <div class="grid grid-2 mb14" v-if="sub === 'tsanomaly' || sub === 'health'">
      <div class="panel" v-if="sub === 'tsanomaly'"><div class="panel-title">{{ t('时序异常识别：{v} 轴端温度趋势（越限预警）', { v: focusLabel }) }}</div>
        <div ref="tempEl" class="chart"></div></div>
      <div class="panel" v-if="sub === 'health'"><div class="panel-title">{{ t('健康度评分趋势（全厂日均 + 14 日滚动均值）') }}</div>
        <div ref="healthEl" class="chart"></div></div>
    </div>
    <div class="panel" v-if="sub === 'health'">
      <div class="panel-title">{{ t('设备健康度快照（按健康度升序，{d}）', { d: E.snapshotDate }) }}</div>
      <table class="tbl">
        <thead><tr><th>{{ t('设备') }}</th><th>{{ t('健康度') }}</th><th>{{ t('退化指标') }}</th><th>{{ t('当前值/阈值') }}</th><th>{{ t('预计故障窗口') }}</th><th>{{ t('建议维护窗口') }}</th><th>{{ t('根因分类') }}</th><th>{{ t('置信度') }}</th></tr></thead>
        <tbody>
          <tr v-for="r in rows.slice(0, 10)" :key="r.equipment" :class="{ 'row-alarm': r.score < 70, 'row-warn': r.score >= 70 && r.score < 80 }">
            <td style="font-weight:700">{{ r.equipment }}</td>
            <td style="font-family:var(--font-num);font-weight:700" :style="{ color: r.score < 70 ? 'var(--alarm)' : (r.score < 80 ? 'var(--warn)' : 'var(--ok)') }">{{ r.score }}</td>
            <td>{{ r.metric }}</td>
            <td style="font-family:var(--font-num)">{{ r.current }} / {{ r.threshold }}</td>
            <td>{{ r.window }}</td><td>{{ r.maintain }}</td><td>{{ r.cause }}</td>
            <td style="font-family:var(--font-num)">{{ r.confidence }}</td>
          </tr>
        </tbody>
      </table>
      <div style="color:var(--text-dim);font-size:var(--fs-sm);margin-top:8px">
        {{ t('共 {a} 台设备 · {b} 个快照日 · 健康度 {min}~{max}（均 {avg}）· 越限 {c} 台；仅展示最低 10 台', {
          a: E.stats.equipment, b: E.stats.snapshots, min: E.stats.min, max: E.stats.max,
          avg: E.stats.avg, c: E.stats.exceeded }) }}</div>
    </div>
  </div>
  <div v-else-if="err" class="panel">
    <div class="panel-title">{{ t('设备数据加载失败') }}</div>
    <div style="color:var(--text-dim)">{{ err }}</div>
  </div>
  <div v-else class="panel" style="color:var(--text-dim)">{{ t('设备数据加载中…') }}</div>
</template>

<script setup>
import { ref, computed, onMounted, watch, nextTick } from 'vue';
import { getEquipment } from '@/api';
import { mountChart, baseAxis, CHART_TEXT, useChartCleanup } from '@/utils/chart';
import { useLocale } from '@/i18n';

const { t, lang } = useLocale();

const props = defineProps({ sub: { type: String, default: 'health' } });

const E = ref(null);
const err = ref('');
const tempEl = ref(null), healthEl = ref(null);
const chartRefs = { temp: null, health: null };

const rows = computed(() => [...E.value.latest].sort((a, b) => a.score - b.score));
const focusLabel = computed(() => {
  const f = E.value.focus || {};
  return (f.equipment || t('焦点设备')) + (f.metric ? '（' + f.metric + '）' : '');
});

function renderCharts() {
  const d = E.value;
  if (props.sub === 'tsanomaly' && tempEl.value && !chartRefs.temp) {
    const th = d.thresholds ? d.thresholds.temp : null;
    chartRefs.temp = mountChart(tempEl.value, {
      backgroundColor: 'transparent', textStyle: CHART_TEXT,
      tooltip: { trigger: 'axis' },
      grid: { left: 46, right: 20, top: 30, bottom: 26 },
      xAxis: baseAxis({ type: 'category', data: d.tempTrend.map((t) => t.date.slice(5)) }),
      yAxis: baseAxis({ type: 'value', name: d.thresholds ? d.thresholds.tempUnit || '℃' : '℃' }),
      series: [{
        name: (d.focus ? d.focus.equipment : '') + t(' 轴端温度（日均）'), type: 'line', smooth: true, symbolSize: 5,
        data: d.tempTrend.map((t) => t.value),
        lineStyle: { color: '#CC000C', width: 2 }, itemStyle: { color: '#CC000C' },
        areaStyle: { color: 'rgba(204,0,12,0.10)' },
        markLine: th == null ? undefined : { symbol: 'none', data: [{ yAxis: th, lineStyle: { color: '#EB6100', type: 'dashed' }, label: { formatter: t('阈值 {v}℃', { v: th }), color: '#EB6100', position: 'insideEndTop' } }] },
      }],
    });
  }
  if (props.sub === 'health' && healthEl.value && !chartRefs.health) {
    chartRefs.health = mountChart(healthEl.value, {
      backgroundColor: 'transparent', textStyle: CHART_TEXT,
      tooltip: { trigger: 'axis' },
      legend: { textStyle: CHART_TEXT, top: 0 },
      grid: { left: 46, right: 20, top: 34, bottom: 26 },
      xAxis: baseAxis({ type: 'category', data: d.healthTrend.map((t) => t.date.slice(5)) }),
      yAxis: baseAxis({ type: 'value', name: t('健康度'), min: 50 }),
      series: [
        { name: t('全厂日均健康度'), type: 'line', smooth: true, data: d.healthTrend.map((t) => t.score),
          lineStyle: { color: '#478FDC', width: 2 }, itemStyle: { color: '#478FDC' } },
        { name: t('14 日滚动均值'), type: 'line', smooth: true, data: d.healthTrend.map((t) => t.score14),
          lineStyle: { color: '#1BA86E', width: 2 }, itemStyle: { color: '#1BA86E' } },
      ],
    });
  }
}

useChartCleanup(
  { get value() { return chartRefs.temp; } },
  { get value() { return chartRefs.health; } }
);

// 子页切换 / 切语言时图表容器或文案重建，旧实例需销毁重挂
function disposeCharts() {
  ['temp', 'health'].forEach((k) => {
    if (chartRefs[k]) { chartRefs[k].dispose(); chartRefs[k] = null; }
  });
}

watch(() => props.sub, async () => {
  disposeCharts();
  await nextTick();
  renderCharts();
});

watch(lang, async () => {
  if (!E.value) return;
  disposeCharts();
  await nextTick();
  renderCharts();
});

onMounted(async () => {
  try {
    E.value = await getEquipment();
    await nextTick();
    renderCharts();
  } catch (e) {
    E.value = null;
    err.value = t('接口调用失败：') + (e.message || e);
  }
});
</script>
