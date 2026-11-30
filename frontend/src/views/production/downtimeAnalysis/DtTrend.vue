<script setup lang="ts">
/**
 * 停机日趋势：计划 / 非计划时长（堆叠柱，单位 h）+ 当日事件数（右轴折线）。
 *
 * 为什么换成小时：单日停机秒数在 2000~20000 之间，秒做刻度用户读不出量级；
 * 事件数（4~20 次）与时长差三个数量级，必须走右轴，否则折线贴地。
 */
import { computed } from 'vue'
import HxChart from '@/components/ui/HxChart.vue'
import type { DtTrendPoint } from '@/api/production'
import { durationText, numberText } from '@/config/production'

const props = defineProps<{
  trend: DtTrendPoint[]
  loading?: boolean
  emptyText?: string
  empty?: boolean
}>()

const days = computed(() => props.trend.map((item) => String(item.date || '').slice(5)))

/** 秒 → 小时（保留两位，柱高才稳定）。 */
const hours = (sec: number | null | undefined) => (
  typeof sec === 'number' && Number.isFinite(sec) ? Number((sec / 3600).toFixed(2)) : 0
)

const option = computed(() => ({
  color: ['#e3792c', '#c9d6e3', '#2f6f9f'],
  grid: { top: 34, right: 12, bottom: 6, left: 8, containLabel: true },
  tooltip: {
    trigger: 'axis',
    axisPointer: { type: 'shadow' },
    valueFormatter: (value: any) => (value == null ? '—' : String(value)),
  },
  legend: { top: 0, right: 0, itemWidth: 10, itemHeight: 10, textStyle: { fontSize: 11 } },
  xAxis: {
    type: 'category',
    data: days.value,
    axisTick: { show: false },
    axisLabel: { fontSize: 11, color: '#6b7785' },
  },
  yAxis: [
    {
      type: 'value',
      name: 'h',
      nameTextStyle: { fontSize: 11, color: '#9aa4ad' },
      splitLine: { lineStyle: { color: '#eef2f7' } },
      axisLabel: { fontSize: 11, color: '#6b7785' },
    },
    {
      type: 'value',
      name: '次',
      minInterval: 1,
      nameTextStyle: { fontSize: 11, color: '#9aa4ad' },
      splitLine: { show: false },
      axisLabel: { fontSize: 11, color: '#6b7785' },
    },
  ],
  series: [
    {
      name: '非计划 h',
      type: 'bar',
      stack: 'sec',
      barMaxWidth: 16,
      data: props.trend.map((item) => hours(item.unplannedSec)),
    },
    {
      name: '计划 h',
      type: 'bar',
      stack: 'sec',
      barMaxWidth: 16,
      data: props.trend.map((item) => hours(item.plannedSec)),
      itemStyle: { borderRadius: [2, 2, 0, 0] },
    },
    {
      name: '事件数',
      type: 'line',
      yAxisIndex: 1,
      smooth: true,
      symbolSize: 5,
      data: props.trend.map((item) => item.events ?? null),
      lineStyle: { width: 2 },
    },
  ],
}))

/** 表尾：窗口内累计，避免用户自己数柱子。 */
const total = computed(() => {
  let unplanned = 0
  let planned = 0
  let events = 0
  props.trend.forEach((item) => {
    unplanned += item.unplannedSec || 0
    planned += item.plannedSec || 0
    events += item.events || 0
  })
  return {
    unplanned: durationText(unplanned),
    planned: durationText(planned),
    events: numberText(events),
  }
})
</script>

<template>
  <section class="prod-panel">
    <div class="prod-panel__head">
      <div>
        <h3>停机日趋势</h3>
        <p>堆叠柱=每日计划 / 非计划停机时长（h），折线=当日事件数（右轴）</p>
      </div>
      <div class="prod-panel__actions muted">
        <template v-if="empty">数据源为空，合计显示 —</template>
        <template v-else>合计 非计划 {{ total.unplanned }} · 计划 {{ total.planned }} · {{ total.events }} 次</template>
      </div>
    </div>
    <HxChart v-if="loading || trend.length" :option="option" :height="250" :loading="loading" />
    <div v-else class="prod-empty">{{ emptyText || '所选窗口内没有停机事件' }}</div>
  </section>
</template>

<style scoped lang="scss">
@use '@/views/production/shared' as *;
</style>
