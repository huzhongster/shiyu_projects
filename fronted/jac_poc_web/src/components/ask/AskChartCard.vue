<template>
  <article v-if="chart" class="ask-chart">
    <div class="ask-chart__head">
      <div class="ask-chart__heading">
        <div class="ask-chart__title">{{ brandText(chart.title || `${chart.label || chart.param} · ${chart.entity}`) }}</div>
        <div class="ask-chart__sub">
          {{ chart.label || chart.param }} · <span class="mono">{{ chart.param }}</span>
          <template v-if="windowText"> · {{ windowText }}</template>
        </div>
      </div>
      <span class="tag" :class="verdictCls">{{ verdictText }}</span>
    </div>

    <div v-if="loading" class="ask-chart__state">{{ t('图表数据加载中…') }}</div>
    <div v-else-if="error" class="ask-chart__state is-error">
      {{ t('图表数据加载失败：') }}{{ brandText(error) }}
    </div>
    <div v-else-if="!data || !data.series || !data.series.length" class="ask-chart__state">
      {{ t('该时间窗内没有可绘制的读数。') }}
    </div>
    <template v-else>
      <div ref="chartEl" class="ask-chart__canvas"></div>
      <div class="ask-chart__meta">
        <span>{{ t('样本') }} <b>{{ count(data.stats && data.stats.n) }}</b></span>
        <span>{{ profileText }}</span>
        <span v-if="data.truncated" class="tag tag-gray">{{ t('已降采样') }}</span>
        <span v-if="data.coarse" class="tag tag-yellow">{{ t('小时聚合') }}</span>
        <span class="tag tag-blue">{{ t('run_state=1') }}</span>
      </div>
      <div v-if="notes.length" class="ask-chart__notes">
        <span v-for="(n, i) in notes" :key="i">· {{ plain(n) }}</span>
      </div>
    </template>
  </article>
</template>

<script setup>
/**
 * AI 问答内联趋势图卡。
 *
 * 为什么卡片只拿“图表元数据”：
 * - SSE 只传 entity/param/window，曲线由 /ts/chart 现查，避免几 MB 数据塞进
 *   模型上下文和消息事件；
 * - 历史会话持久化的是元数据，刷新后用同一精确时间窗重放；
 * - 图表数据失败时只影响卡片，不影响文字答案。
 */
import { computed, nextTick, onMounted, ref, shallowRef, watch } from 'vue';
import { getTsChart } from '@/api';
import { disposeChart, mountChart, useChartCleanup } from '@/utils/chart';
import { buildTsChartOption } from '@/utils/tsChartOption';
import { useLocale } from '@/i18n';
import { brandText } from '@/chat/presentation';

const props = defineProps({
  chart: { type: Object, required: true },
});
const { t } = useLocale();

const chartEl = ref(null);
const chartRef = shallowRef(null);
const data = ref(null);
const loading = ref(false);
const error = ref('');

const windowText = computed(() => {
  const w = (data.value && data.value.window) || props.chart.window || {};
  return w.start && w.stop ? `${w.start} ~ ${w.stop}` : '';
});
const verdictText = computed(() => {
  const v = (data.value && data.value.summary && data.value.summary.verdict)
    || (props.chart.summary && props.chart.summary.verdict) || '';
  return { normal: t('正常'), warning: t('关注'), abnormal: t('异常'), insufficient: t('数据不足') }[v] || t('—');
});
const verdictCls = computed(() => {
  const v = (data.value && data.value.summary && data.value.summary.verdict)
    || (props.chart.summary && props.chart.summary.verdict) || '';
  return v === 'abnormal' ? 'tag-red' : (v === 'warning' ? 'tag-yellow' : (v === 'normal' ? 'tag-green' : 'tag-gray'));
});
const profileText = computed(() => {
  const d = data.value;
  if (!d) return '';
  if (d.profile === 'decimated') {
    return `${t('降采样')} ${Math.round((d.bucketMs || 0) / 1000)}s`;
  }
  return t('原始点');
});
const notes = computed(() => ((data.value && data.value.notes) || []).slice(0, 2));
const count = (v) => (v == null ? '—' : Number(v).toLocaleString());
const plain = (v) => String(v || '');

function render() {
  const el = chartEl.value;
  const spec = data.value;
  if (!el || !spec || !spec.series || !spec.series.length) return;
  if (chartRef.value) {
    disposeChart(chartRef.value);
    chartRef.value = null;
  }
  chartRef.value = mountChart(el, buildTsChartOption(spec, t), { notMerge: true });
}

async function load() {
  if (!props.chart || !props.chart.query) return;
  loading.value = true;
  error.value = '';
  data.value = null;
  try {
    const q = props.chart.query || {};
    data.value = await getTsChart({
      entity: q.entity,
      param: q.param,
      start: q.start,
      end: q.end,
      methods: Array.isArray(q.methods) ? q.methods.join(',') : (q.methods || ''),
      run_state: q.runState == null ? 1 : q.runState,
      max_points: q.maxPoints || 800,
    });
  } catch (e) {
    error.value = (e && e.message) || String(e);
  } finally {
    loading.value = false;
    await nextTick();
    render();
  }
}

watch(() => props.chart && props.chart.id, () => load(), { flush: 'post' });
onMounted(load);
useChartCleanup(chartRef);
</script>

<style scoped>
.ask-chart {
  width: 100%;
  margin-top: 12px;
  border: 1px solid var(--c-line-strong);
  border-radius: var(--r-md);
  background: var(--c-bg);
  overflow: hidden;
}
.ask-chart__head {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 12px 8px;
  border-bottom: 1px solid var(--c-line);
}
.ask-chart__heading { flex: 1; min-width: 0; }
.ask-chart__title {
  font-size: var(--fs-body);
  font-weight: 700;
  color: var(--c-text-1);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ask-chart__sub {
  margin-top: 2px;
  font-size: var(--fs-sm);
  color: var(--c-text-3);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ask-chart__canvas { width: 100%; height: 320px; }
.ask-chart__state {
  padding: 20px 12px;
  font-size: var(--fs-sm);
  color: var(--c-text-3);
}
.ask-chart__state.is-error { color: var(--c-danger); }
.ask-chart__meta {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 2px 12px 10px;
  font-size: var(--fs-sm);
  color: var(--c-text-3);
}
.ask-chart__meta b { color: var(--c-text-1); font-family: var(--font-num); }
.ask-chart__notes {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 0 12px 10px;
  font-size: var(--fs-xs);
  line-height: 17px;
  color: var(--c-text-3);
}
.mono { font-family: var(--font-num); }
</style>
