<script setup lang="ts">
import { computed } from 'vue'
import Bar1 from '@/components/charts/Bar1.vue'
import type { EfficiencyDimension } from '../api'

// 通用维度排行模块参数。
const props = withDefaults(defineProps<{ title: string; hint: string; data: EfficiencyDimension[]; loading?: boolean; color?: string }>(), {
  loading: false,
  color: '#3478d4',
})

// 转换横向排行图配置。
const chartData = computed(() => ({
  option: {
    grid: { top: 8, left: 8, right: 42, bottom: 8, containLabel: true },
    xAxis: { type: 'value', axisLabel: { show: false }, splitLine: { show: false } },
    yAxis: { type: 'category', inverse: true, data: props.data.map(item => item.dimension_value), axisLine: { show: false }, axisTick: { show: false }, axisLabel: { color: '#455166', width: 125, overflow: 'truncate' } },
    series: [{ type: 'bar', barWidth: 12, data: props.data.map(item => item.saved_hours), itemStyle: { color: props.color, borderRadius: [0, 3, 3, 0], borderWidth: 0 }, label: { show: true, position: 'right', formatter: '{c} h', color: '#667085', fontSize: 12 } }],
  },
  data: props.data.map(item => ({ name: item.dimension_value, value: item.saved_hours, unit: '小时' })),
} as any))
</script>

<template>
  <section class="panel" v-loading="props.loading">
    <h2>{{ props.title }}</h2><p>{{ props.hint }}</p>
    <Bar1 v-if="props.data.length" :custom-data="chartData" style="height: auto" />
    <el-empty v-else :image-size="70" />
  </section>
</template>

<style scoped lang="scss">
.panel { min-height: 10rem; max-height: 30rem; padding: var(--spac-sm); border: 1px solid var(--el-border-color-lighter); border-radius: 6px; background: #fff; overflow: auto; }
h2 { margin: 0; font-size: 1.05rem; } p { margin: .25rem 0 .75rem; color: var(--el-text-color-secondary); font-size: .8rem; }
</style>
