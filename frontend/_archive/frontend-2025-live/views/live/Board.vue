<template>
  <div class="lv-board">
    <LiveKpiBar :kpis="kpis" :loading="loading" />

    <div class="grid grid-2">
      <section class="panel">
        <div class="panel-title">
          {{ t('窗口内工序与节拍') }}
          <span class="lv-sub mono">{{ windowLabel }}</span>
        </div>
        <HxChart v-if="trendHasData" :option="trendOption" :height="240" :loading="loading" />
        <HxEmpty v-else :text="t('这个窗口里没有已完成工序')" :desc="t('把窗口调大（8 小时 → 24 小时 → 3 天）再看。')" />
      </section>

      <section class="panel">
        <div class="panel-title">
          {{ t('最新事件') }}
          <span class="lv-sub">{{ t('工序 / NG / 按键呼叫') }}</span>
        </div>
        <LiveEventFeed :events="events" :limit="10" :loading="loading" />
      </section>
    </div>

    <section class="panel">
      <div class="panel-title">
        {{ t('工位状态') }}
        <span class="lv-sub">{{ t('{n} 个工位 · 点卡片看明细', { n: stations.length }) }}</span>
      </div>
      <div v-if="stations.length" class="lv-stations">
        <StationCard v-for="s in stations" :key="s.code" :station="s" @open="openStation" />
      </div>
      <HxEmpty v-else :text="t('还没有工位数据')" />
    </section>
  </div>
</template>

<script setup>
/**
 * 实时看板：一屏看全。
 *
 * 数据全部来自父级传下来的**同一个快照**（见 `views/live/index.vue` 的注释），
 * 所以 KPI 的 `steps`、趋势分桶之和、每个工位卡上的 `steps` 三者必然相等。
 */
import { computed } from 'vue';
import { useRouter } from 'vue-router';
import { useLocale } from '@/i18n';
import HxChart from '@/components/ui/HxChart.vue';
import HxEmpty from '@/components/ui/HxEmpty.vue';
import LiveKpiBar from '@/components/live/LiveKpiBar.vue';
import LiveEventFeed from '@/components/live/LiveEventFeed.vue';
import StationCard from '@/components/live/StationCard.vue';
import { baseAxis } from '@/utils/chart';
import { WINDOW_LABEL } from '@/api/live';

const props = defineProps({
  /** `/live/snapshot` 的 `data` 段 */
  snapshot: { type: Object, default: null },
  loading: { type: Boolean, default: false },
  windowMin: { type: Number, default: 1440 },
});

const { t } = useLocale();
const router = useRouter();

const kpis = computed(() => (props.snapshot && props.snapshot.kpis) || null);
const stations = computed(() => (props.snapshot && props.snapshot.stations) || []);
const events = computed(() => (props.snapshot && props.snapshot.events) || []);
const series = computed(() => (props.snapshot && props.snapshot.series) || {});

const windowLabel = computed(() => t(WINDOW_LABEL[props.windowMin] || ''));

const trendHasData = computed(() => {
  const s = series.value;
  return Boolean(s.steps && s.steps.some((v) => Number(v) > 0));
});

const trendOption = computed(() => {
  const s = series.value;
  const labels = s.labels || [];
  return {
    animation: false, // 轮询每 5s 换一次数据，带过渡会看起来在抖
    grid: { left: 46, right: 54, top: 34, bottom: 30 },
    tooltip: { trigger: 'axis' },
    legend: {
      top: 0,
      itemWidth: 10,
      itemHeight: 10,
      textStyle: { color: '#6B7280', fontSize: 12 },
      data: [t('工序'), t('NG'), t('平均节拍')],
    },
    xAxis: baseAxis({ type: 'category', data: labels, boundaryGap: true }),
    yAxis: [
      baseAxis({ type: 'value', name: t('条'), nameTextStyle: { color: '#6B7280', fontSize: 11 } }),
      baseAxis({
        type: 'value',
        name: t('秒'),
        nameTextStyle: { color: '#6B7280', fontSize: 11 },
        splitLine: { show: false },
      }),
    ],
    series: [
      {
        name: t('工序'),
        type: 'bar',
        data: s.steps || [],
        barMaxWidth: 16,
        itemStyle: { color: '#409EFF', borderRadius: [3, 3, 0, 0] },
      },
      {
        name: t('NG'),
        type: 'bar',
        data: s.ng || [],
        barMaxWidth: 16,
        itemStyle: { color: '#EA4335', borderRadius: [3, 3, 0, 0] },
      },
      {
        name: t('平均节拍'),
        type: 'line',
        yAxisIndex: 1,
        data: s.avg_cycle_s || [],
        smooth: true,
        symbol: 'circle',
        symbolSize: 5,
        connectNulls: false,
        lineStyle: { width: 2, color: '#FF9800' },
        itemStyle: { color: '#FF9800' },
      },
    ],
  };
});

const openStation = (station) => router.push({ path: '/live/stations', query: { code: station.code } });
</script>

<style scoped>
.lv-board {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.lv-sub {
  margin-left: 8px;
  font-size: 12px;
  font-weight: 400;
  color: var(--c-text-3);
}

.lv-stations {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(184px, 1fr));
  gap: 10px;
}
</style>
