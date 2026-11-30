<script setup lang="ts">
import { computed } from 'vue'
import Line1 from '@/components/charts/Line1.vue'
import { granularityOptions, type TimelineItem } from '../api'

// 趋势数据及当前粒度。
const props = defineProps<{ data: TimelineItem[]; granularity: string; loading: boolean }>()
// 通知父组件切换趋势粒度。
const emit = defineEmits<{ 'update:granularity': [value: string] }>()

// 将接口数据转换为公共折线图结构。
const chartData = computed(() => ({
  option: {
    color: ['#3478d4', '#d48a17'],
    xAxis: { data: props.data.map(item => item.period) },
    grid: { top: 42, right: 20, bottom: 8, left: 8, containLabel: true },
    yAxis: [
      { type: 'value', name: '小时', splitLine: { lineStyle: { color: '#e8edf4', type: 'dashed' } } },
      { type: 'value', name: '元', splitLine: { show: false } },
    ],
    series: [
      { yAxisIndex: 0, lineStyle: { color: '#3478d4', width: 2 }, areaStyle: { color: 'rgba(52,120,212,.08)' } },
      { yAxisIndex: 1, lineStyle: { color: '#d48a17', width: 2 } },
    ],
  },
  data: [
    { name: '节省工时', value: props.data.map(item => item.saved_hours), unit: '小时' },
    { name: '节省价值', value: props.data.map(item => item.saved_value), unit: '元' },
  ],
} as any))
</script>

<template>
  <section class="panel" v-loading="props.loading">
    <div class="panel-head">
      <div><h2>人效趋势</h2><p>等效节省工时与节省价值</p></div>
      <el-segmented :model-value="props.granularity" :options="granularityOptions" @change="emit('update:granularity', $event)" />
    </div>
    <div v-if="props.data.length" class="chart"><Line1 :custom-data="chartData" /></div>
    <el-empty v-else :image-size="70" />
  </section>
</template>

<style scoped lang="scss">
.panel { min-height: 23rem; padding: var(--spac-sm); border: 1px solid var(--el-border-color-lighter); border-radius: 6px; background: #fff; }
.panel-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 1rem; }
h2 { margin: 0; font-size: 1.05rem; } p { margin: .25rem 0 0; color: var(--el-text-color-secondary); font-size: .8rem; }
.chart { height: 18rem; margin-top: .5rem; }
</style>
